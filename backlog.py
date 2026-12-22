"""Human-maintained CSV. Derived outcomes are kept outside the source list."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile

from checks import Hold, require
from gate import git
from trial_policy import control_dir

FIELDS="id title kind order rev state file criteria expect depends audit value impact effort".split()
def home():
    return control_dir().parent/"desk"

WORKERS={
    "haiku":{"instanceId":"claudeAgent","model":"claude-haiku-4-5"},
    "luna":{"instanceId":"codex","model":"gpt-6-luna","options":[{"id":"reasoningEffort","value":"low"}]},
    "luna5":{"instanceId":"codex","model":"gpt-5.6-luna","options":[{"id":"reasoningEffort","value":"low"}]},
}
DEFAULT={"build":"haiku","check":"luna","audit":"luna5","budget":12}


def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile("w",encoding="utf8",dir=path.parent,delete=False) as file:
        json.dump(data,file,ensure_ascii=False,indent=2)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name,path)


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def settings():
    path=home()/"settings.json"
    return read(path) if path.exists() else DEFAULT.copy()


def validate(config):
    require(all(config.get(k) in WORKERS for k in ("build","check","audit")),"Unknown worker")
    require(len({config[k] for k in ("build","check","audit")})==3,"Use a different model for each role")
    require(all(WORKERS[config["build"]]["instanceId"]!=WORKERS[config[k]]["instanceId"]
                for k in ("check","audit")),"BUILD and reviewers must use different providers")
    require(type(config["budget"])==int and 2<=config["budget"]<=24,"Choose 2 to 24 worker starts")


def csv_text(rows):
    stream=io.StringIO(newline="")
    writer=csv.DictWriter(stream,fieldnames=FIELDS,lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def load(path):
    raw=Path(path).read_bytes()
    require(len(raw)<=500000,"List is too large")
    reader=csv.DictReader(io.StringIO(raw.decode("utf-8-sig")),strict=True)
    require(reader.fieldnames==FIELDS,"Use the CSV template or Migrate")
    tasks={}
    for row in reader:
        require(None not in row and all(isinstance(v,str) and len(v)<=1000 for v in row.values()),
                f"Malformed row {reader.line_num}")
        item={k:v.strip() for k,v in row.items()}
        key=item["id"]
        require(re.fullmatch("[A-Z][A-Z0-9_-]{0,29}",key) and key not in tasks,"Invalid or duplicate ID "+key)
        require(item["title"] and item["kind"] in ("fix","finish","new") and
                item["state"] in ("ready","postponed","decision","done","draft") and
                item["audit"] in ("yes","no") and re.fullmatch("[0-9]{1,8}",item["order"])
                and re.fullmatch("[1-9][0-9]{0,6}",item["rev"]),key+" invalid fields")
        if item["state"]=="ready":
            require(item["criteria"] and item["expect"] and
                    re.fullmatch(r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:json|txt|md)",item["file"])
                    and item["file"].split("/")[-1].lower() not in ("agents.md","claude.md","settings.json","mcp.json"),
                    key+" needs a safe text file, criteria and check")
        tasks[key]=item
    require(0<len(tasks)<=400,"Choose 1 to 400 rows")
    seen=set()
    def visit(key,stack):
        require(key in tasks and key not in stack,"Unknown or cyclic dependency "+key)
        if key in seen:
            return
        for dep in tasks[key]["depends"].split():
            visit(dep,stack|{key})
            require(tasks[key]["kind"]=="new" or tasks[dep]["kind"]!="new","Promote the prerequisite "+dep)
        seen.add(key)
    for key in tasks:
        visit(key,set())
    return sorted(tasks.values(),key=lambda x:(x["kind"]=="new",int(x["order"]),x["id"]))


def signature(item):
    return digest({k:v for k,v in item.items() if k not in ("order","value","impact","effort","state")})


def project(config):
    validate(config)
    require("repo" in config and "list" in config,"Choose a lab project and list first")
    repo=Path(config["repo"]).resolve(strict=True)
    require((repo/".git").is_dir() and (repo/".git/kazt3-lab").is_file(),"Select an initialized lab clone")
    return repo


def ledger(config):
    return project(config)/".git/kazt3"


def receipt(config,item):
    return ledger(config)/(item["id"]+"-"+item["rev"]+".json")


def rows(config):
    tasks=load(config["list"])
    folder=ledger(config)
    blocked=set()
    first=False
    done={t["id"] for t in tasks if t["state"]=="done"}
    result=[]
    for task in tasks:
        key=task["id"]
        file=task["file"].casefold()
        state=task["state"]
        reason=task["criteria"] if state=="decision" else ""
        if state in ("ready","decision"):
            path=receipt(config,task)
            if task["kind"]!="new":
                first=True
            if path.exists():
                rec=read(path)
                state,reason=rec["state"],rec["reason"]
                if rec["signature"]!=signature(task):
                    state,reason="stale","Scope changed. Review the previous run and raise rev."
                elif state=="review":
                    ref=rec["branch"]
                    if git(project(config),"for-each-ref","--format=%(objectname)",ref)!=rec["candidate"]:
                        state,reason="stale","Review branch moved. Reconcile it before proceeding."
            elif any(int(p.stem.rsplit("-",1)[1])>=int(task["rev"]) for p in folder.glob(key+"-*.json")
                     if p.stem.rsplit("-",1)[0]==key):
                state,reason="stale","Use a newer revision."
            elif state=="ready":
                pending=set(task["depends"].split())-done
                if pending:
                    state,reason="waiting","Complete "+" ".join(sorted(pending))
                elif "*" in blocked or file in blocked:
                    state,reason="waiting","Resolve overlapping work first"
                elif first and task["kind"]=="new":
                    state,reason="waiting","Fix and Finish take priority"
            blocked.add(file or "*")
        result.append((task,state,reason))
    return result


def legacy(path):
    require(path.stat().st_size<=200000,"Import up to 200 KB at a time")
    text=path.read_text(encoding="utf-8-sig")
    if path.suffix.lower()==".csv":
        reader=csv.DictReader(io.StringIO(text),strict=True)
        require(reader.fieldnames,"CSV needs a header")
        titles=[k for k in reader.fieldnames if k.lower().strip() in ("task","title","name","summary")]
        require(titles,"Name a CSV column title, task, summary or name")
        pairs=[(r.get(titles[0]),json.dumps(r,ensure_ascii=False)) for r in reader]
    else:
        pairs=[]
        for line in text.splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                title=re.sub(r"^\s*(?:[-*+]|\d+[.)])?\s*(?:\[[xX ]\])?\s*","",line)
                pairs.append((title,line))
    require(0<len(pairs)<=400,"Choose 1 to 400 tasks")
    def safe(v):
        v=v.strip()
        return "'"+v if v.startswith(("=","+","-","@")) else v
    result=[]
    for n,(title,original) in enumerate(pairs,1):
        require(title and title.strip() and len(original)<998,"Missing or long row "+str(n))
        result.append(dict(id=f"M{n:03}",title=safe(title),kind="finish",order=str(n*10),rev="1",
                           state="draft",criteria=safe(original),audit="no"))
    return result


def migrate(source,dest,assist=None):
    require(dest.suffix.lower()==".csv" and not dest.exists() and source.resolve()!=dest.resolve(),
            "Choose a new CSV filename. Existing files stay intact.")
    original=source.read_bytes()
    items=legacy(source)
    if assist:
        suggestions=assist([{"id":r["id"],"title":r["title"]} for r in items])
        require(isinstance(suggestions,dict) and set(suggestions)=={r["id"] for r in items},"Missing suggestions")
        for r in items:
            values=suggestions[r["id"]]
            require(isinstance(values,list) and len(values)==3 and values[0] in ("fix","finish","new")
                    and values[1] in ("Low","Medium","High") and values[2] in ("XS","S","M","L","XL"),
                    "Invalid suggestion")
            r["kind"],r["value"],r["effort"]=values
    require(source.read_bytes()==original,"Source changed during import")
    with dest.open("x",encoding="utf-8-sig",newline="") as out:
        out.write(csv_text(items))
    return len(items)
