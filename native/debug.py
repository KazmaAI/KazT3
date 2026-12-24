"""KazT3 debug log: what the helper did, step by step, for finding out why something went wrong.

Off unless the settings say "debug": true, or the environment variable KAZT3_DEBUG is 1 for one
command. Then every helper command, every Git and GitHub CLI call and the full output of the
project's own commands is appended to <home>/debug.log. Standard library only, and nothing of
kaz.py is used here: the window writes its own unexpected errors to the same file.

No secret is written: no environment values, no data that was piped into a call, and whatever
looks like a token or is one of the owner's "never_publish" words becomes ***.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path

NAME, OLDER = "debug.log", "debug.1.log"
LIMIT = 20 * 1024 * 1024  # bytes; past it the file becomes OLDER and a new one is started
SWITCH = "KAZT3_DEBUG"
# The same names as kaz.SECRET_NAMES, which the helper hands over itself; this copy is for the window.
SECRET_NAMES = r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|COOKIE|DATABASE_URL|_DSN$)"
# Tokens that are recognised by their own shape, wherever they stand.
SHAPES = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[\w-]{20,}|xox[abprs]-[\w-]{10,})"
                    r"|(?i:\bbearer\s+[\w.~+/=-]{8,})")
URL_SIGN_IN = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/@\"']+@")

_file = None      # where to write; None while the switch is off
_words = None     # the owner's words that are never written
_named = None     # NAME=value and NAME: value
_flag = None      # --name, whose value is the next argument
_waiting = None   # the start of a command, until it is known where to write


def on():
    return _file is not None


def forced():
    """Switched on from outside for this one command, which also works when the settings cannot be read."""
    return os.environ.get(SWITCH) == "1"


def place():
    return str(_file) if _file else ""


def file_in(home):
    return Path(home) / NAME


def start(home, never_publish=(), names=None):
    """Write from now on, into this folder."""
    global _file, _words, _named, _flag, _waiting
    words = sorted({str(word) for word in never_publish or () if word}, key=len, reverse=True)
    # "ends in" cannot be said in the middle of an expression, and an option is written --api-key
    names = (names or SECRET_NAMES).replace("$", "").replace("_?", "[_-]?")
    _words = re.compile("|".join(map(re.escape, words)), re.I) if words else None
    _named = re.compile(rf"(?i)([\w.-]*{names}[\w.-]*[\"']?\s*[=:]\s*[\"']?)[^\s\"',;&]+")
    _flag = re.compile(rf"(?i)--?[\w-]*{names}[\w-]*")
    _file = file_in(home)
    if _waiting:
        (at, what, text), _waiting = _waiting, None
        write(what, text, at=at)


def stop():
    global _file, _waiting
    _file = _waiting = None


def configure(settings, names=None):
    """After the settings were read: on or off as they say."""
    if settings.get("debug") is True or forced():
        start(settings["home"], settings.get("never_publish") or (), names)
    else:
        stop()


def start_without_settings(settings_file, names=None):
    """For KAZT3_DEBUG=1: write before the settings are known to be valid, as near to the home folder as can be told."""
    raw = {}
    if settings_file:
        try:
            raw = json.loads(Path(settings_file).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            pass
    raw = raw if isinstance(raw, dict) else {}
    home = raw.get("home") or raw.get("work_dir")
    if not (isinstance(home, str) and home):
        home = Path(settings_file).resolve().parent if settings_file else tempfile.gettempdir()
    words = raw.get("never_publish")
    start(Path(home).expanduser().resolve(), words if isinstance(words, list) else (), names)


def clock():
    return time.monotonic()


def masked(text):
    """The text without anything that looks like a secret and without the owner's words."""
    text = URL_SIGN_IN.sub(r"\1***@", SHAPES.sub("***", text))
    if _named:
        text = _named.sub(r"\1***", text)
    return _words.sub("***", text) if _words else text


def shown(argv):
    """A command line as one text. The value after an option such as --token is left out too."""
    parts, hide = [], False
    for part in map(str, argv):
        parts.append("***" if hide else part)
        hide = bool(_flag and _flag.fullmatch(part))
    return json.dumps(parts, ensure_ascii=False)


def write(what, text, *, since=None, more="", at=None):
    """One line, and under it `more` as an indented block. Never fails: a log must not break the work."""
    if _file is None:
        return
    try:
        stamp = (at or datetime.now()).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        took = "-" if since is None else str(round((time.monotonic() - since) * 1000))
        line = masked(str(text)).replace("\r", "").replace("\n", "\\n")
        block = f"{stamp} pid {os.getpid():<6} {took:>7} ms  {what:<8} {line}\n"
        if more:
            block += "".join(f"    | {row}\n" for row in masked(more).replace("\r", "").split("\n"))
        _append(block.encode("utf-8", "backslashreplace"))
    except Exception:  # noqa: BLE001  whatever it is, the command goes on
        pass


def _append(block):
    try:
        if _file.stat().st_size > LIMIT:
            os.replace(_file, _file.with_name(OLDER))  # fails while another command writes; the next one does it
    except OSError:
        pass
    for _ in (1, 2):
        try:
            return _append_windows(block) if os.name == "nt" else _append_posix(block)
        except FileNotFoundError:
            _file.parent.mkdir(parents=True, exist_ok=True)  # the first command in a new home folder


def _append_posix(block):
    # Append mode and one write: commands that run at the same time cannot mix or lose their lines.
    out = os.open(_file, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        while block:
            block = block[os.write(out, block):]
    finally:
        os.close(out)


def _append_windows(block):
    """Python's append mode on Windows first looks for the end and then writes, so two writers can overwrite each
    other. A file opened for appending only lets the system do both in one step."""
    import ctypes
    from ctypes import wintypes
    system = ctypes.WinDLL("kernel32", use_last_error=True)
    system.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                   wintypes.DWORD, wintypes.HANDLE)
    system.CreateFileW.restype = wintypes.HANDLE
    system.WriteFile.argtypes = (wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD, wintypes.LPDWORD, wintypes.LPVOID)
    system.CloseHandle.argtypes = (wintypes.HANDLE,)
    # FILE_APPEND_DATA; others may read, write, rename and delete meanwhile; OPEN_ALWAYS; FILE_ATTRIBUTE_NORMAL
    out = system.CreateFileW(str(_file), 0x0004, 0x0007, None, 4, 0x0080, None)
    if out in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        written = wintypes.DWORD(0)
        if not system.WriteFile(out, block, len(block), ctypes.byref(written), None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        system.CloseHandle(out)


def _text(value):
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value or "")


def call(what, argv, cwd, since, result, output=b"", data=None, note=""):
    """A program that was run: `result` is its exit code or what happened instead. Piped-in data only as its length."""
    if _file is None:
        return
    text = (f"exit {result}" if isinstance(result, int) else str(result)) + f"  in {cwd}  {shown(argv)}"
    if data:
        text += f"  (stdin: {len(data.encode() if isinstance(data, str) else data)} bytes, not written here)"
    write(what, text + (f"  {note}" if note else ""), since=since, more=_text(output).strip("\n"))


def command_starts(command, details):
    """Remember the start of a helper command. It is written as soon as it is known where to."""
    global _waiting
    stop()  # each command decides anew: the one before may have had other settings
    given = {key: value for key, value in details.items()
             if not (key == "command" or value is None or value is False or value == [] or value == "" or callable(value))}
    shown_details = json.dumps(given, ensure_ascii=False, default=str)
    _waiting = (datetime.now(), "start", f"{command} {shown_details}")
    if forced():
        start_without_settings(details.get("settings"))
    return time.monotonic()


def forget_start():
    global _waiting
    _waiting = None


def command_ends(command, since, answer):
    if _file is None:
        return
    parts = [f"{key}={_short(answer[key])}" for key in ("stage", "outcome") if isinstance(answer, dict) and key in answer]
    write("end", f"{command} after {time.monotonic() - since:.3f} s  " + "  ".join(parts), since=since)


def _short(value, limit=200):
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def failure(where, since=None, error=None):
    """An unexpected error with its traceback. `error` is (kind, value, traceback), or the one being handled."""
    if _file is None:
        return
    import traceback  # only here, so that a helper with the switch off does not load it
    lines = traceback.format_exception(*error) if error else [traceback.format_exc()]
    write("error", f"{where}: unexpected error", since=since, more="".join(lines).rstrip("\n"))
