"""Single-machine fixture permissions and read-only T3 evidence. No grant is shipped."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from contextlib import closing
from functools import cache

from checks import Hold, require


@cache
def local_appdata():
    """Use the account environment even when a launcher redirects USERPROFILE."""
    # SHGetFolderPathW can resolve a trial home, or fail with ERROR_PATH_NOT_FOUND.
    # The signed-in account must have one control directory across all shells.
    token = ctypes.c_void_p()
    kernel = ctypes.windll.kernel32
    process = ctypes.c_void_p(-1)  # current process pseudo-handle
    access = 0x0008 | 0x0002  # TOKEN_QUERY | TOKEN_DUPLICATE
    if not ctypes.windll.advapi32.OpenProcessToken(process, access, ctypes.byref(token)):
        raise Hold(f"Cannot identify the Windows account (error {kernel.GetLastError()}).")
    buf = ctypes.create_unicode_buffer(32768)
    try:
        expand = ctypes.windll.userenv.ExpandEnvironmentStringsForUserW
        if not expand(token, "%LOCALAPPDATA%", buf, len(buf)):
            raise Hold(f"Cannot resolve the account's Local AppData (Windows error {kernel.GetLastError()}).")
    finally:
        kernel.CloseHandle(token)
    folder = Path(buf.value)
    require(folder.is_absolute() and folder.is_dir(),
            "Windows Local AppData is unavailable. Check the signed-in account's profile folder.")
    return folder


def control_dir():
    return local_appdata() / "KazT3" / "trials"


def claude_settings(path):
    """Exclude session bookkeeping, retain effective project and global controls."""
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
        # Claude appends connection history on first use. Only the top-level
        # string list is bookkeeping. Pin project settings and all other MCP keys.
        if path.parent.name == ".claude" and isinstance(state, dict):
            history = state.get("claudeAiMcpEverConnected")
            if isinstance(history, list) and all(
                isinstance(item, str) and 0 < len(item) <= 256 and item.isprintable()
                for item in history
            ):
                del state["claudeAiMcpEverConnected"]
        def controls(obj):
            require(isinstance(obj,dict), "profile-format")
            def counters(key, value):
                return (key=="pluginUsage" and isinstance(value,dict)
                        and all(isinstance(row,dict) and set(row)<={"lastUsedAt","lastUsedNumStartups","usageCount"}
                                and all(isinstance(v,(int,str)) for v in row.values())
                                for row in value.values()))
            return {k:v for k,v in obj.items()
                    if not counters(k,v) and v not in (None, {}, [], "") and re.search(
                        "mcp|tool|hook|permission|trust|allowed|denied|agent|plugin|model|setting|env|policy|command|instruction|sandbox",
                        k,re.I)}
        settings=controls(state)
        projects=state.get("projects",{})
        require(isinstance(projects,dict),"profile-format")
        active={k:controls(v) for k,v in projects.items() if controls(v)}
        if active:
            settings["projects"]=active
        return json.dumps(settings,sort_keys=True).encode() if settings else b""
    except (OSError, ValueError, RecursionError):
        raise Hold("profile-format") from None


def inventory(home):
    """Only sign-in homes dedicated to this trial. Never read credential files."""
    require(home.is_dir() and home.resolve() == home.absolute(), "profile-location")
    digest = hashlib.sha256()
    for component in (".claude", ".codex"):
        path = home / component
        require(path.is_dir() and path.resolve() == path, "profile-location")
    for item in sorted(home.rglob("*")):
        require(not item.is_symlink() and not item.is_junction(), "profile-link")
        rel = item.relative_to(home)
        if item.is_file() and (item.name.lower() in {
                "settings.json","settings.local.json","config.toml","hooks.json","agents.md",
                "claude.md",".claude.json",".mcp.json","mcp.json","managed-settings.json"
            } or {"hooks","skills","plugins","agents","rules","commands"} & set(rel.as_posix().lower().split("/"))):
            data = claude_settings(item) if item.name.lower()==".claude.json" else item.read_bytes()
            if re.fullmatch(r"\.claude/plugins/store/cc-plugin-agents-md_builtin-[0-9a-f]+\.json(?:\.tmp\.[0-9a-f]{8})?",rel.as_posix()):
                try:
                    row=json.loads(data)
                    if (isinstance(row,dict) and set(row)=={"usage-rows-queued"} and
                        re.fullmatch(r"[0-9a-f-]{36} claude-md-or-agents-md ok",str(row["usage-rows-queued"]))):
                        continue
                except ValueError:
                    pass  # Hash unrecognized files in full.
            if data or item.name.lower()!=".claude.json":
                digest.update(rel.as_posix().encode()+b"\0"+hashlib.sha256(data).digest())
    return digest.hexdigest()


def claim(directory, mode, revision, roles):
    """Consume the entire grant, including on crash. Shared across clones and fixture homes."""
    try:
        grant = json.loads((directory/"grant.json").read_text(encoding="utf-8"))
        require(isinstance(grant,dict) and isinstance(grant.get("id"),str)
                and re.fullmatch("[0-9a-f]{32}",grant["id"]),
                "invalid-grant")
        require(grant.get("mode")==mode and mode in ("pair","reverse","review","defect","pair-dirty","reverse-dirty",
                "reverse-both","reverse-prepare","pair-freeze","reverse-freeze","pair-timeout") and
                grant.get("revision")==revision and grant.get("limit")== (2 if mode in (
                    "review","defect","pair-dirty","reverse-dirty","pair-timeout") else 4),
                "grant-scope")
        require(grant.get("roles")==roles and isinstance(roles,dict) and set(roles)=={"builder","checker"},
                "grant-roles")
        require(directory.resolve()==directory.absolute(), "grant-location")
        require(grant.get("profile")==inventory(directory/"profile"), "profile-drift")
        marker = directory / (grant["id"]+".used")
        with marker.open("x",encoding="utf-8") as f:
            json.dump(grant,f)
            f.flush()
            os.fsync(f.fileno())
        return grant
    except FileExistsError:
        raise Hold("grant-already-used") from None
    except (OSError,ValueError,TypeError):
        raise Hold("grant-unavailable") from None


def display_counts(root):
    try:
        return counts(root)
    except Hold:
        return "usage unknown"


def sonar_clear(result):
    """This hook can report a JSON block with exit code zero. Silence means allow."""
    require(result.returncode == 0 and not result.stdout.strip() and not result.stderr.strip(),
            "sonar-not-clear")


def counts(root, *, run=None, expected=None):
    """Require an exact match of completed T3 steps, replies, threads, attempts and turns."""
    try:
        logs=root/"userdata/logs"
        trace=logs/"server.trace.ndjson"
        require(list(logs.glob("server.trace*")) == [trace],"usage-trace")
        auxiliary=records=0
        with trace.open(encoding="utf-8") as f:
            for line in f:
                event=json.loads(line)
                require(isinstance(event,dict) and isinstance(event.get("name"),str),"usage-trace")
                records+=1
                auxiliary+=int(event["name"]=="TextGeneration.generate")
        require(records>0,"usage-trace")
        db=root/"userdata/statev2.sqlite"
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=2)) as c:
            c.execute("BEGIN")
            attempts,turns=[c.execute("SELECT COUNT(*) FROM orchestration_v2_projection_"+table).fetchone()[0]
                            for table in ("run_attempts","provider_turns")]
            if expected is not None:
                require(attempts==turns==len(expected),"turn-budget")
                roles=c.execute("""
                    SELECT s.name,a.provider,a.provider_instance_id,s.thread_id,s.result_json
                    FROM workflow_steps s JOIN orchestration_v2_projection_run_attempts a
                      ON s.thread_id=a.thread_id AND s.turn_id=a.run_id
                    JOIN orchestration_v2_projection_provider_turns t
                      ON t.run_attempt_id=a.attempt_id AND t.thread_id=s.thread_id
                    WHERE s.run_id=? AND s.kind='agent' AND s.status='completed'
                      AND a.status='completed' AND t.status='completed'
                """,(run,)).fetchall()
                require(len(roles)==len(expected)==len({r[3] for r in roles})
                        and {r[0] for r in roles}==set(expected),"role-evidence")
                for role,provider,instance,thread,result in roles:
                    require(thread and instance==provider==expected[role][0] and
                            json.loads(result)==expected[role][1],"reply-evidence")
                require(not auxiliary,"unexpected-generation")
        return dict(attempts=attempts,turns=turns,auxiliary=auxiliary,used=max(attempts,turns)+auxiliary)
    except (sqlite3.Error,OSError,TypeError,ValueError):
        raise Hold("usage-unavailable") from None
