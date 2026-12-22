"""Local role preference. Choosing workers never starts T3 or issues a grant."""
import os
import tempfile

from checks import Hold, require

MODELS = {
    "opus": dict(instanceId="claudeAgent", model="claude-opus-5-6"),
    "astra": dict(instanceId="codex", model="gpt-6.3-astra",
                  options=[dict(id="reasoningEffort", value="medium")]),
}
LABELS = {"opus": "Claude Opus 5.6", "astra": "Codex Astra 6.3 Medium"}
OTHER = {"opus": "astra", "astra": "opus"}


def saved(directory):
    try:
        value = (directory / "builder.txt").read_text(encoding="utf8").strip()
    except FileNotFoundError:
        return "opus"
    except (OSError, UnicodeError):
        raise Hold("Cannot read the saved builder") from None
    require(value in MODELS, "Invalid saved builder. Set BUILD to opus or astra.")
    return value


def assignment(directory, mode):
    # Historic fault probes retain their explicit provider directions.
    if mode in ("pair", "reverse"):
        builder = saved(directory)
        if mode == "reverse":
            builder = OTHER[builder]
    else:
        builder = "astra" if mode.startswith("reverse-") else "opus"
    return dict(builder=MODELS[builder], checker=MODELS[OTHER[builder]])


def configure(directory, args):
    args = [x.lower() for x in args]
    if args == ["menu"]:
        print("1  BUILD Opus    CHECK Astra")
        print("2  BUILD Astra   CHECK Opus")
        choice = input("Choose 1 or 2, or press Enter to keep current roles > ").strip()
        require(choice in ("", "1", "2"), "Choose 1 or 2")
        args = ["build", {"1": "opus", "2": "astra"}[choice]] if choice else []
    if args and args != ["show"]:
        if args == ["swap"]:
            builder = OTHER[saved(directory)]
        else:
            require(len(args) == 2 and args[0] in ("build", "check"),
                    "Use roles.cmd build opus, roles.cmd build astra or roles.cmd swap")
            role, name = args
            if name in ("gemini","antigravity"):
                raise Hold("Gemini is not connected. Saved roles are unchanged.")
            require(name in MODELS, "Choose opus or astra")
            builder = name if role == "build" else OTHER[name]
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as out:
            out.write((builder+"\n").encode())
            out.flush()
            os.fsync(out.fileno())
        try:
            os.replace(out.name, directory / "builder.txt")
        finally:
            if os.path.exists(out.name):
                os.unlink(out.name)
    builder = saved(directory)
    print("BUILD   " + LABELS[builder])
    print("CHECK   " + LABELS[OTHER[builder]])
    print("Fresh T3 threads per task. Gemini unavailable. No workers started.")
    print("Change with roles.cmd menu, roles.cmd swap or roles.cmd build astra.")
