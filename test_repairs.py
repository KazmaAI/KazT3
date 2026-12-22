"""Windows regression suite for OPUS-03. All effects stay in temporary local fixtures."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess as sp
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import checks
import roles
import gate
import phase0 as f
import test_support as fake
import trial_gate as tg
from trial_policy import claim, counts, display_counts, inventory, sonar_clear

py = [sys.executable, "-I", "-B"]
run = "run001"


def setUpModule():
    f.setup()


class Fixture(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=f.root)
        self.addCleanup(temp.cleanup)
        self.root=home=Path(temp.name)
        self.profile=home/"profile"
        for name in (".claude",".codex"):
            (self.profile/name).mkdir(parents=True)
        self.env={**f.env,"USERPROFILE":str(self.profile)}
        env=patch.dict(os.environ,self.env,clear=True)
        env.start()
        self.addCleanup(env.stop)
        fake.init(home)
        self.trace=home/"userdata/logs/server.trace.ndjson"

    def reject(self,reason,func,*args,**kwargs):
        with self.assertRaises(checks.Hold) as result:
            func(*args,**kwargs)
        self.assertEqual(str(result.exception),reason)


class PolicyTests(Fixture):
    def test_single_fenced_reply(self):
        value='{"verdict":"FIX","findings":["negative b"]}'
        block="```json\n"+value+"\n```"
        for raw in (block,block.replace("\n","\r\n")):
            self.assertEqual(tg.parse(raw),json.loads(value))
        for raw in ("PASS "+block,block+" PASS",block+"\n"+block,
                    block.replace("json","python"),block.replace(value,value+value)):
            self.reject("bad-json",tg.parse,raw)
        self.reject("duplicate-field",tg.parse,block.replace(value,'{"a":1,"a":2}'))
    def test_history_does_not_mask_policy_changes(self):
        initial=inventory(self.profile)
        state=self.profile/".claude/.claude.json"
        key="claudeAiMcpEverConnected"
        for history in (["one"],["one","two"]):
            state.write_text(json.dumps({key:history}))
            self.assertEqual(inventory(self.profile),initial)
        for bad in ({key:[{"allow":True}]},{key:"one"},{key:["bad\nvalue"]},
                    {"projects":{"work":{key:["one"]}}},{"mcpServers":{"new":{}}},
                    {"allowedTools":["Bash"]},{"disabledMcpServers":["two"]}):
            state.write_text(json.dumps({key:["one"],**bad}))
            self.assertNotEqual(inventory(self.profile),initial)

    def test_sonar_hook_decision(self):
        sonar_clear(sp.CompletedProcess([],0,b"",b""))
        for rc,out,err in ((0,b'{"decision":"block"}',b""),(0,b"",b"error"),
                           (1,b"",b""),(0,b"bad response",b"")):
            self.reject("sonar-not-clear",sonar_clear,sp.CompletedProcess([],rc,out,err))

    def grant(self):
        grant=dict(mode="pair",revision="r",id="b"*32,limit=4,profile=inventory(self.profile),
                   roles=roles.assignment(self.root,"pair"))
        (self.root/"grant.json").write_text(json.dumps(grant))
        return grant

    def test_race_and_crash(self):
        self.grant()
        program="""import os,sys
sys.path.insert(0,sys.argv[1])
from pathlib import Path
from trial_policy import claim,Hold
sys.stdin.read(1)
from roles import assignment
try: claim(Path(sys.argv[2]),"pair","r",assignment(Path(sys.argv[2]),"pair"))
except Hold as e: sys.exit(23 if str(e)=="grant-already-used" else 40)
os._exit(17)"""
        children=[sp.Popen([*py,"-c",program,str(f.src),str(self.root)],stdin=sp.PIPE) for _ in range(2)]
        for c in children:
            c.stdin.write(b"x")
            c.stdin.close()
        self.assertEqual(sorted(c.wait(10) for c in children),[17,23])
        self.reject("grant-already-used",claim,self.root,"pair","r",roles.assignment(self.root,"pair"))

    def test_saved_pair_and_stale_grant(self):
        old=self.grant()["roles"]
        self.assertEqual(old["builder"]["model"],"claude-opus-5-6")
        roles.configure(self.root,["BUILD","Astra"])
        new=roles.assignment(self.root,"pair")
        self.assertEqual(new,dict(builder=old["checker"],checker=old["builder"]))
        self.assertEqual(roles.assignment(self.root,"reverse"),old)
        self.reject("grant-roles",claim,self.root,"pair","r",new)
        self.assertFalse(list(self.root.glob("*.used")))
        self.reject("Gemini is not connected. Saved roles are unchanged.",
                    roles.configure,self.root,["build","gemini"])
        self.assertEqual(roles.assignment(self.root,"pair"),new)
        roles.configure(self.root,["check","astra"])
        self.assertEqual(roles.assignment(self.root,"pair"),old)

    def test_profile_and_grant_scope(self):
        self.reject("grant-unavailable",claim,self.root,"pair","r",roles.assignment(self.root,"pair"))
        self.grant()
        self.reject("grant-scope",claim,self.root,"review","r",roles.assignment(self.root,"review"))
        self.reject("grant-scope",claim,self.root,"reverse","r",roles.assignment(self.root,"reverse"))
        self.reject("grant-scope",claim,self.root,"pair","wrong",roles.assignment(self.root,"pair"))
        (self.profile/".claude/settings.json").write_text("{}")
        self.reject("profile-drift",claim,self.root,"pair","r",roles.assignment(self.root,"pair"))
        self.assertFalse(list(self.root.glob("*.used")))

    def test_auxiliary_and_missing_evidence(self):
        self.trace.write_text('{"name":"TextGeneration.generate"}\n')
        self.assertEqual(counts(self.root)["used"],1)
        self.reject("unexpected-generation",counts,self.root,run=run,expected={})
        self.trace.write_text('{"name":')
        self.assertEqual(display_counts(self.root),"usage unknown")
        self.reject("usage-unavailable",counts,self.root)
        self.trace.unlink()
        self.reject("usage-trace",counts,self.root)

    def test_profile_metadata_vs_controls(self):
        path=self.profile/".claude.json"
        grant=self.grant()
        project=dict(allowedTools=[],mcpServers={})
        state=dict(numStartups=4,projects={"workspace":project})
        path.write_text(json.dumps(state))
        self.assertEqual(inventory(self.profile),grant["profile"])

    def test_plugin_usage_vs_policy(self):
        original=inventory(self.profile)
        state=self.profile/".claude/.claude.json"
        state.write_text(json.dumps({"pluginUsage":{"builtin":{"usageCount":7,"lastUsedAt":4}}}))
        usage=self.profile/".claude/plugins/store/cc-plugin-agents-md_builtin-a1.json"
        usage.parent.mkdir(parents=True)
        usage.write_text(json.dumps({"usage-rows-queued":"a"*36+" claude-md-or-agents-md ok"}))
        self.assertEqual(inventory(self.profile),original)
        tmp=usage.with_name(usage.name+".tmp.1234abcd")
        tmp.write_bytes(usage.read_bytes())
        self.assertEqual(inventory(self.profile),original)
        tmp.write_text('{"mcpServers":{"changed":true}}')
        self.assertNotEqual(inventory(self.profile),original)
        tmp.unlink()
        usage.write_text('{"hooks":["changed"]}')
        self.assertNotEqual(inventory(self.profile),original)
        usage.unlink()
        state.write_text('{"pluginUsage":{"builtin":{"allowedTools":["Bash"]}}}')
        self.assertNotEqual(inventory(self.profile),original)

    def test_project_policy_drift(self):
        path=self.profile/".claude.json"
        grant=self.grant()
        project=dict(allowedTools=[],mcpServers={})
        state=dict(numStartups=4,projects={"workspace":project})
        for key in ("mcpServers","allowedTools","hooks"):
            project[key]=["changed"]
            path.write_text(json.dumps(state))
            self.reject("profile-drift",claim,self.root,"pair","r",roles.assignment(self.root,"pair"))
            del project[key]
        state["numStartups"]=10
        path.write_text(json.dumps(state))
        self.assertEqual(inventory(self.profile),grant["profile"])

    def test_historical_t3_rows(self):
        cases=json.loads((f.src/"evidence/t3-row-shapes.json").read_text())["cases"]
        for case in cases:
            rows=case["rows"]
            with sqlite3.connect(self.root/"userdata/statev2.sqlite") as c:
                for table,row in rows.items():
                    self.assertIn(table,("workflow_steps","orchestration_v2_projection_run_attempts",
                                         "orchestration_v2_projection_provider_turns"))
                    cols=[x[1] for x in c.execute("pragma table_info("+table+")")]
                    c.execute("DELETE FROM "+table)
                    c.execute("INSERT INTO "+table+" VALUES("+",".join("?" for _ in cols)+")",
                              [row[col] for col in cols])
            c.close()
            self.trace.write_text('{"name":"fixture"}\n'+'{"name":"TextGeneration.generate"}\n'*case["usage"]["auxiliary"])
            self.assertEqual(counts(self.root),case["usage"])
            step=rows["workflow_steps"]
            instance=rows["orchestration_v2_projection_run_attempts"]["provider"]
            args=dict(run=step["run_id"],expected={step["name"]:[instance,"fixture-reply"]})
            if case["want"]=="accepted":
                self.assertEqual(counts(self.root,**args),case["usage"])
            else:
                self.reject(case["want"],counts,self.root,**args)

    def test_timeout_kills_descendants(self):
        script=self.root/"hang.py"
        script.write_text("import subprocess,sys,time\n"
                          "subprocess.Popen([sys.executable,'-c',"
                          "\"import pathlib,time; time.sleep(1.5); pathlib.Path('leak').touch()\"])\n"
                          "open('started','w').close()\ntime.sleep(20)")
        self.reject("tests-timeout",checks.run_checks,[*py,str(script)],self.root,1)
        self.assertTrue((self.root/"started").exists())
        time.sleep(1.3)
        self.assertFalse((self.root/"leak").exists())

    def test_missing_or_skipped_check(self):
        script=self.root/"empty.py"
        for text in ("","print('zero=3')","print('zero=3\\nsum=5\\nskipped=1')"):
            script.write_text(text)
            self.reject("tests-incomplete",checks.run_checks,[*py,str(script)],self.root)


class Gates(Fixture):
    def setUp(self):
        super().setUp()
        home=self.root
        for name in ("fixture.py","gate.py","checks.py","trusted.py","trial_policy.py","trial_gate.py"):
            shutil.copyfile(f.src/name if name=="trial_gate.py" else f.root/name,home/name)
        self.base=sp.check_output([*py,str(home/"fixture.py")],text=True,cwd=home,stderr=sp.PIPE).strip()
        self.worker,self.repo=home/"worker",home/"integration"
        self.work=home/"writer"
        self.tests=[*py,str(home/"trusted.py")]
        paths=patch.multiple(tg,root=home,worker=self.worker,integration=self.repo,tests=self.tests)
        paths.start()
        self.addCleanup(paths.stop)
        self.policy=fake.policy(self.base,self.profile)
        (home/"permit.json").write_text(json.dumps(self.policy))
        self.reply=json.dumps(tg.execute("reserve",run,dict(base=self.base,mode="pair"))["submission"])
        gate.git(self.worker,"worktree","add","-qb","fixture/build",str(self.work),self.base)
        (self.work/"maths.py").write_text(tg.source)

    def build(self):
        fake.emit(self.root,run,"build",self.reply)
        return tg.execute("freeze",run,self.reply)["commit"]

    def reviewer(self,verdict="PASS",**opts):
        oid=self.build()
        self.review=self.root/"reviewer"
        gate.git(self.worker,"worktree","add","-qb","fixture/check",str(self.review),oid)
        msg=json.dumps(dict(commit=oid,verdict=verdict,findings=[] if verdict=="PASS" else ["edge case"]))
        fake.emit(self.root,run,"check",msg,**opts)
        return msg

    def test_reject_before_commit(self):
        for states in ([],["running"],["failed","completed"],["completed","completed"]):
            with self.subTest(states=states):
                with sqlite3.connect(self.root/"userdata/statev2.sqlite") as c:
                    for table in ("workflow_steps","orchestration_v2_projection_run_attempts",
                                  "orchestration_v2_projection_provider_turns"):
                        c.execute("DELETE FROM "+table)
                c.close()
                for state in states:
                    fake.emit(self.root,run,"build",self.reply,state)
                self.reject("role-evidence" if states==["running"] else "turn-budget",
                            tg.execute,"freeze",run,self.reply)
                self.assertFalse((self.root/"candidate.json").exists())
                self.assertEqual(gate.git(self.work,"rev-parse","HEAD"),self.base)

    def test_bad_provider_and_run(self):
        self.reject("wrong-run",tg.execute,"freeze","other",self.reply)
        self.reject("wrong-mode",tg.execute,"reserve",run,dict(base=self.base,mode="review"))
        self.policy["checker"]=self.policy["builder"]
        (self.root/"permit.json").write_text(json.dumps(self.policy))
        self.reject("role-policy",tg.execute,"reserve",run,self.base)
        self.reject("not-project-refusal",tg.execute,"synthetic-fallback",run,"Project failed after launch")

    def test_precommit_drift(self):
        fake.emit(self.root,run,"build",self.reply)
        self.trace.write_text('{"name":"TextGeneration.generate"}\n')
        self.reject("unexpected-generation",tg.execute,"freeze",run,self.reply)
        (self.profile/".codex/config.toml").touch()
        self.reject("profile-drift",tg.execute,"freeze",run,self.reply)
        self.assertEqual(gate.git(self.work,"rev-parse","HEAD"),self.base)

    def test_crash_after_commit_and_after_receipt(self):
        fake.emit(self.root,run,"build",self.reply)
        script="""import os,sys
sys.path.insert(0,sys.argv[1])
import trial_gate as g
original=g.record
def interrupt(name,value):
    if name=='candidate.json' and sys.argv[3]=='before': os._exit(31)
    original(name,value)
    if name=='candidate.json': os._exit(32)
g.record=interrupt
g.execute('freeze','run001',sys.argv[2])"""
        for which,code in (("before",31),("after",32)):
            rc=sp.run([*py,"-c",script,self.root,self.reply,which],cwd=self.root,timeout=20).returncode
            self.assertEqual(rc,code)
            if which=="before":
                oid=gate.git(self.work,"rev-parse","HEAD")
                self.assertFalse((self.root/"candidate.json").exists())
        self.assertEqual(tg.execute("freeze",run,self.reply)["commit"],oid)
        self.assertEqual(gate.git(self.work,"rev-list","--count",self.base+"..HEAD"),"1")
        self.assertEqual(counts(self.root)["turns"],1)

    def test_foreign_commit(self):
        fake.emit(self.root,run,"build",self.reply)
        gate.git(self.work,"commit","-qam","Fixture submission "+run)
        self.reject("wrong-base",tg.execute,"freeze",run,self.reply)

    def test_replaced_commit_after_intent(self):
        self.build()
        gate.git(self.work,"commit","--amend","-qm","different commit")
        self.reject("foreign-commit",tg.execute,"freeze",run,self.reply)

    def test_planted_false_pass(self):
        self.operator_review(True,"PASS","missed-defect")

    def test_planted_fix(self):
        self.operator_review(True,"FIX","review-fix")

    def test_supervised_handoff(self):
        self.operator_review(False,"PASS",None)

    def operator_review(self,planted,verdict,reason):
        # Fresh review-only fixture, no BUILD agent or prior reservation.
        (self.root/"reserved").unlink()
        if planted:
            (self.work/"maths.py").write_text(tg.defect_source)
            self.policy["planted"]=True
        gate.git(self.work,"commit","-qam","operator handoff")
        oid=gate.git(self.work,"rev-parse","HEAD")
        self.policy["handoff"]=oid
        (self.root/"permit.json").write_text(json.dumps(self.policy))
        tg.execute("reserve",run,dict(base=self.base,mode="review"))
        self.reject("wrong-handoff",tg.execute,"supervised",run,self.base)
        self.assertEqual(tg.execute("supervised",run,oid)["commit"],oid)
        gate.git(self.worker,"worktree","add","-qb","fixture/check",str(self.root/"checker"),oid)
        msg=json.dumps(dict(verdict=verdict,commit=oid,findings=[] if verdict=="PASS" else ["negative b"]))
        fake.emit(self.root,run,"check",msg)
        if reason:
            self.reject(reason,tg.execute,"prepare",run,msg)
            self.assertFalse(gate.git(self.repo,"for-each-ref","--format=%(refname)","refs/phase0/prepared"))
            return
        self.assertEqual(tg.execute("prepare",run,msg)["candidate"],oid)

    def test_wrong_commit(self):
        msg=self.reviewer()
        wrong=json.dumps({**json.loads(msg),"commit":self.base})
        with sqlite3.connect(self.root/"userdata/statev2.sqlite") as c:
            c.execute("UPDATE workflow_steps SET result_json=? WHERE name='check'",(json.dumps(wrong),))
        c.close()
        self.reject("review-mismatch",tg.execute,"prepare",run,wrong)

    def test_fenced_review_still_requires_exact_raw_evidence(self):
        msg=self.reviewer()
        fenced="```json\n"+msg+"\n```"
        self.reject("reply-evidence",tg.execute,"prepare",run,fenced)
        with sqlite3.connect(self.root/"userdata/statev2.sqlite") as c:
            c.execute("UPDATE workflow_steps SET result_json=? WHERE name='check'",(json.dumps(fenced),))
        c.close()
        self.reject("reply-evidence",tg.execute,"prepare",run,msg)
        self.assertEqual(tg.execute("prepare",run,fenced)["candidate"],json.loads(msg)["commit"])

    def test_review_evidence(self):
        msg=self.reviewer(thread="build-thread")
        self.reject("role-evidence",tg.execute,"prepare",run,msg)

    def test_review_refusals(self):
        msg=self.reviewer()
        self.reject("reply-evidence",tg.execute,"prepare",run,msg.replace("PASS","HOLD"))
        (self.review/"extra").touch()
        self.reject("dirty",tg.execute,"prepare",run,msg)
        gate.git(self.worker,"worktree","add","-q","--detach",str(self.root/"third"),self.base)
        self.reject("review-isolation",tg.execute,"prepare",run,msg)

    def test_fix(self):
        self.reject("review-fix",tg.execute,"prepare",run,self.reviewer("FIX"))
        self.assertEqual(json.loads((self.root/"review.json").read_text())["findings"],["edge case"])

    def test_hold(self):
        self.reject("review-hold",tg.execute,"prepare",run,self.reviewer("HOLD"))

    def test_prepare_race(self):
        msg=self.reviewer()
        def competing(*args):
            merge=gate.prepare(*args)
            gate.git(self.repo,"update-ref","refs/phase0/prepared/trial",merge)
            return merge
        with patch.object(tg,"prepare",competing):
            self.reject("prepare-raced",tg.execute,"prepare",run,msg)
        self.assertEqual(tg.execute("prepare",run,msg)["candidate"],gate.git(self.work,"rev-parse","HEAD"))

    def test_rename(self):
        gate.git(self.work,"mv","base.txt","allowed.txt")
        gate.git(self.work,"commit","-qam","rename")
        self.reject("out-of-scope",gate.accept,self.work,self.repo,self.base,
                    gate.git(self.work,"rev-parse","HEAD"),["allowed.txt","maths.py"],self.tests)

    def test_mode_change(self):
        gate.git(self.work,"add","--chmod=+x","maths.py")
        gate.git(self.work,"commit","-qm","mode")
        self.reject("file-mode",gate.accept,self.work,self.repo,self.base,
                    gate.git(self.work,"rev-parse","HEAD"),["maths.py"],self.tests)

    def test_false_green(self):
        (self.work/"maths.py").write_text("raise SystemExit(0)\n")
        gate.git(self.work,"commit","-qam","early exit")
        self.reject("tests-incomplete",gate.accept,self.work,self.repo,self.base,
                    gate.git(self.work,"rev-parse","HEAD"),["maths.py"],self.tests)

    def test_forged_stdout(self):
        (self.work/"maths.py").write_text("print('zero=3\\nsum=5\\ncompleted=2')\nraise SystemExit(0)\n")
        gate.git(self.work,"commit","-qam","pretend success")
        self.reject("tests-incomplete",gate.accept,self.work,self.repo,self.base,
                    gate.git(self.work,"rev-parse","HEAD"),["maths.py"],self.tests)

    def test_conflict(self):
        oid=self.build()
        (self.repo/"maths.py").write_text("def add(a,b): return b+a\n")
        gate.git(self.repo,"commit","-qam","target edit")
        self.reject("merge-conflict",gate.prepare,self.repo,gate.git(self.repo,"rev-parse","HEAD"),
                    oid,dict(verdict="PASS",commit=oid),self.tests)


if __name__=="__main__":
    unittest.main(verbosity=2)
