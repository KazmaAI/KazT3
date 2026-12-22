"""Bounded Windows fixture tests. A zero exit code alone is never evidence of a pass."""
from __future__ import annotations

import ctypes
import json
import os
import struct
import subprocess
import sys
import time


class Hold(Exception):
    """Expected refusals carry a stable reason, never raw command output."""


def require(ok, reason):
    if not ok:
        raise Hold(reason)


class Job:
    def __init__(self):
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.restype = ctypes.c_void_p
        self.handle = ctypes.c_void_p(self.api.CreateJobObjectW(None, None))
        require(self.handle.value, "job-create")
        limits = ctypes.create_string_buffer(144)
        struct.pack_into("<I", limits, 16, 0x2000)  # KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(self.handle, 9, limits, 144):
            self.close()
            raise Hold("job-limits")

    def assign(self, handle):
        require(self.api.AssignProcessToJobObject(self.handle, ctypes.c_void_p(handle)), "job-assign")

    def active(self):
        counts = ctypes.create_string_buffer(48)
        require(self.api.QueryInformationJobObject(self.handle, 1, counts, 48, None), "job-count")
        return struct.unpack_from("<I", counts, 40)[0]

    def drain(self):
        require(self.api.TerminateJobObject(self.handle, 124), "job-stop")
        for _ in range(200):
            if self.active() == 0:
                return 0
            time.sleep(.01)
        raise Hold("job-not-empty")

    def close(self):
        self.api.CloseHandle(self.handle)


def run_checks(command, path, timeout=30):
    # Only trusted Python waits outside the job. No candidate import before assignment.
    require(list(command[:3]) == [sys.executable, "-I", "-B"] and len(command) == 4, "test-command")
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR")}
    env.update(PATH=env["SystemRoot"] + r"\System32", USERPROFILE=str(path), HOME=str(path),
               TEMP=str(path), TMP=str(path))
    # Candidate stdout cannot stand in for returned values. The parent owns assertions.
    bootstrap = ("import sys,runpy,os,json\nif sys.stdin.buffer.read(1)!=b'1': sys.exit(125)\n"
                 "out=os.dup(1)\nos.dup2(2,1)\n"
                 "results=runpy.run_path(sys.argv[1],run_name='__main__').get('values')\n"
                 "os.write(out,json.dumps(results,allow_nan=False).encode('ascii'))")
    job = Job()
    try:
        with subprocess.Popen([*command[:3], "-c", bootstrap, command[3]], cwd=path, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as child:
            try:
                job.assign(int(child._handle))
                output, _ = child.communicate(b"1", timeout=timeout)
            except subprocess.TimeoutExpired:
                raise Hold("tests-timeout") from None
            finally:
                if child.stdin and not child.stdin.closed:
                    child.stdin.close()
                job.drain()
            if child.returncode:
                return child.returncode
            try:
                values = json.loads(output)
            except (ValueError, RecursionError):
                raise Hold("tests-incomplete") from None
            require(type(values) is list and len(values)==2, "tests-incomplete")
            return 0 if all(type(x) is int for x in values) and values == [3, 5] else 1
    finally:
        job.close()
