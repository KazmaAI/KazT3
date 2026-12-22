"""Local regression checks. No T3 server or live workers."""
import copy
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import desk
import backlog as b
import lab_gate as g
from gate import git,Hold


class WindowsProfile(unittest.TestCase):
    def test_redirected_shell_still_uses_account_settings(self):
        # Fresh processes avoid reusing the in-process path cache.
        script = ("import sys; sys.path.insert(0,sys.argv[1]); "
                  "from trial_policy import control_dir; import backlog; "
                  "print(control_dir(),backlog.home())")
        def resolve(env):
            return subprocess.check_output(
                [sys.executable,"-I","-B","-c",script,str(desk.SRC)],env=env)

        expected=resolve(os.environ)
        with tempfile.TemporaryDirectory() as shadow:
            env=dict(os.environ,USERPROFILE=shadow,HOME=shadow,LOCALAPPDATA=shadow,APPDATA=shadow)
            self.assertEqual(resolve(env),expected)
            # An existing shadow tree must not become a second control directory.
            (Path(shadow)/"AppData/Local/KazT3/desk").mkdir(parents=True)
            self.assertEqual(resolve(env),expected)
            self.assertNotIn(os.fsencode(shadow),expected)


class Lab(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        p=patch.object(b,"home",return_value=self.folder/"settings")
        p.start()
        self.addCleanup(p.stop)
        self.source=desk.SRC/"examples/list.csv"
        self.path=self.folder/"tasks.csv"
        self.tasks=b.load(self.source)
        self.cfg=dict(b.DEFAULT,repo=str(self.folder),list=str(self.path))

    def rows(self):
        self.path.write_text(b.csv_text(self.tasks),encoding="utf8")
        (self.folder/".git").mkdir(exist_ok=True)
        (self.folder/".git/kazt3-lab").touch()
        return [x[1] for x in b.rows(self.cfg)]

    def test_disconnected_status_keeps_worker_preferences(self):
        cfg=dict(b.DEFAULT,build="sonnet")
        b.save(b.home()/"settings.json",cfg)
        with patch("builtins.print") as output, patch.object(desk,"session") as worker:
            desk.show(b.settings())
        self.assertIn("No project connected",output.call_args.args[0])
        worker.assert_not_called()
        self.assertEqual(b.settings(),cfg)
        with self.assertRaises(Hold):
            desk.dispatch(cfg)

    def test_queue(self):
        self.assertEqual([x["id"] for x in self.tasks],["L001","L002","L003","L004"])
        self.assertEqual(self.rows(),["ready","ready","decision","waiting"])
        self.tasks[1]["file"]=self.tasks[0]["file"].upper().replace(".JSON",".json")
        self.assertEqual(self.rows()[1],"waiting")
        self.tasks[0]["state"]="postponed"
        self.assertEqual(self.rows()[1],"ready")
        self.tasks[3]["depends"]=""
        self.assertEqual(self.rows()[-1],"waiting")
        self.tasks[1]["depends"]="L004"
        with self.assertRaises(Hold):
            self.rows()

    def test_migrate(self):
        src=desk.SRC/"examples/legacy.md"
        old=src.read_bytes()
        self.assertEqual(b.migrate(src,self.path),3)
        self.assertTrue(all(t["state"]=="draft" for t in b.load(self.path)))
        for name in (src,self.path):
            with self.assertRaises(Hold):
                b.migrate(src,name)
        self.assertEqual(src.read_bytes(),old)
        with self.assertRaises(Hold):
            b.migrate(src,self.folder/"bad.csv",lambda titles:{})
        self.assertFalse((self.folder/"bad.csv").exists())

    def test_review(self):
        for x in (dict(verdict="PASS",commit="other",findings=[]),
                  dict(verdict="PASS",commit="c",findings=["oops"]),
                  dict(verdict="FIX",commit="c",findings=[])):
            with self.assertRaises(Hold):
                g.verdict(x,"c")

    def test_edit_preserves_old_list_and_checks_before_save(self):
        self.rows()
        old=self.path.read_bytes()
        item=self.tasks[0]
        with self.assertRaises(Hold):
            b.edit(self.path,item,dict(item,file="../outside.md"))
        self.assertEqual(old,self.path.read_bytes())
        b.edit(self.path,item,dict(item,state="postponed",order="99"))
        self.assertIn(old,[p.read_bytes() for p in (b.home()/"backups").glob("*.csv")])
        self.assertEqual(b.load(self.path)[0]["id"],"L002")
        with self.assertRaises(Hold):
            b.edit(self.path,item,item)

    def test_no_role_fallback(self):
        with self.assertRaises(Hold):
            b.validate(dict(b.DEFAULT,check="opus"))
        with self.assertRaises(Hold):
            b.preflight(dict(b.DEFAULT,build="opus"))
        with patch.object(b,"agy",side_effect=Hold("offline")):
            with self.assertRaisesRegex(Hold,"offline"):
                b.preflight(dict(b.DEFAULT,build="gemini"))

    def test_switching_lists_cannot_hide_conflicts(self):
        self.rows()
        b.save(b.ledger(self.cfg)/"OTHER-1.json",dict(file="shipping.json",state="review"))
        self.assertEqual(self.rows()[0],"waiting")
        self.assertEqual(self.rows()[1],"ready")

    def test_missing_receipt_cannot_resume(self):
        self.rows()
        with self.assertRaisesRegex(Hold,"Unresolved worker"):
            desk.finalize(self.cfg,self.tasks[0],dict(key="L001-"+"a"*32))

    def test_repair_and_audit(self):
        desk.init(self.folder/"lab")
        repo=b.project(b.settings())
        base=git(repo,"rev-parse","HEAD")
        s=dict(task=self.tasks[1],base=base,need_audit=True,repo=str(repo),root=str(self.folder),repairs=0,
               old=git(repo,"show",base+":guide.md",raw=True),roles={k:b.WORKERS[v] for k,v in b.DEFAULT.items()
               if k!="budget"},limit=12,expected={},seen=[],seed="seed")
        answer=lambda v:json.dumps(dict(verdict=v,commit=s["oid"],findings=[] if v=="PASS" else ["fix"]))
        submit=lambda i:json.dumps(dict(content=str(i)+" "+s["task"]["expect"]))
        self.assertEqual(g.advance(s,None)["name"],"build-0")
        for i in range(4):
            self.assertEqual(g.advance(s,submit(i))["name"],"check-"+str(i))
            if i==3:
                with self.assertRaisesRegex(Hold,"Three repairs"):
                    g.advance(copy.deepcopy(s),answer("FIX"))
                self.assertEqual(g.advance(s,answer("PASS"))["name"],"audit-3")
                self.assertEqual(g.advance(s,answer("PASS"))["finish"],s["oid"])
            elif i==0:
                self.assertEqual(g.advance(s,answer("PASS"))["name"],"audit-0")
                self.assertEqual(g.advance(s,answer("FIX"))["name"],"build-1")
            else:
                self.assertEqual(g.advance(s,answer("FIX"))["name"],"build-"+str(i+1))
        self.assertEqual(git(repo,"rev-parse","HEAD"),base)
        self.assertFalse(git(repo,"status","--porcelain"))

    def test_json(self):
        old='{"standard":500,"free_from":50000}'
        self.assertFalse(g.check_content(old,old.replace("50000","5000"),"json:free_from=5000"))
        self.assertTrue(g.check_content(old,'{"free_from":5000}',"json:free_from=5000"))
        self.assertTrue(g.check_content(old,'{"standard":90,"standard":500,"free_from":5000}',"json:free_from=5000"))


if __name__=="__main__":
    unittest.main(verbosity=2)
