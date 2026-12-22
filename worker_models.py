"""Named T3 worker selections. The UI, CLI, grants and receipt checks share this catalog."""
from __future__ import annotations

ROLES = ("build", "check", "audit")
DEFAULT = {"build": "haiku", "check": "luna", "audit": "luna5", "budget": 12}
PROVIDERS = {"claudeAgent": "Claude", "codex": "Codex", "antigravity": "Gemini"}
GROK_STATUS = "Grok Build unavailable. The T3 Cursor connection needs a separate sign-in and verified model list."
WORKERS = {}
LABELS = {}
GROUPS = {}
FAMILY = {}
OPT_IN = set()
LEVELS = ("low", "medium", "high", "xhigh")


def add(provider, key, title, model, default="low", levels=LEVELS):
    """Preserve the original short keys, including Opus with provider-default effort."""
    group = PROVIDERS[provider] + " / " + title
    choices = GROUPS[group] = {}
    for effort in levels:
        alias = key if effort == default else key + "-" + effort
        worker = {"instanceId": provider, "model": model}
        if provider == "antigravity":
            worker["model"] += "-" + effort
        elif effort != "default":
            option = "effort" if provider == "claudeAgent" else "reasoningEffort"
            worker["options"] = [{"id": option, "value": effort}]
        choices[effort] = alias
        FAMILY[alias] = group
        WORKERS[alias] = worker
        # Conservative consent policy, not a claim about provider pricing.
        if alias not in {"haiku", "luna", "luna5", "gemini"}:
            OPT_IN.add(alias)
        label = title + (" " + effort.title() if effort != "default" else "")
        LABELS[alias] = label + (" *" if alias in OPT_IN else "")


add("claudeAgent", "haiku", "Haiku 4.5", "claude-haiku-4-5", "default", ("default",))
for key, title, slug in (
    ("haiku55", "Haiku 5.5", "haiku-5-5"),
    ("sonnet", "Sonnet 5.6", "sonnet-5-6"),
    ("sonnet55", "Sonnet 5.5", "sonnet-5-5"),
    ("opus", "Opus 5.6", "opus-5-6"),
    ("opus55", "Opus 5.5", "opus-5-5"),
    ("fable", "Fable 5.2", "fable-5-2"),
):
    add("claudeAgent", key, title, "claude-" + slug, "default", ("default", *LEVELS))

for key, title, model in (
    ("luna", "Luna 6", "gpt-6-luna"),
    ("luna5", "Luna 5.6", "gpt-5.6-luna"),
    ("astra", "Astra 6.3", "gpt-6.3-astra"),
    ("astra62", "Astra 6.2", "gpt-6.2-astra"),
    ("astra6", "Astra 6", "gpt-6-astra"),
    ("sol62", "Sol 6.2", "gpt-6.2-sol"),
    ("sol61", "Sol 6.1", "gpt-6.1-sol"),
    ("sol6", "Sol 6", "gpt-6-sol"),
    ("terra", "Terra 6.1", "gpt-6.1-terra"),
):
    add("codex", key, title, model, "medium" if key == "astra" else "low")

for key, title, model in (
    ("gemini", "Flash 3.8", "gemini-3.8-flash"),
    ("helium", "Helium", "gemini-helium"),
    ("carbon", "Carbon", "gemini-4-carbon"),
    ("neon", "Neon", "gemini-4-neon"),
    ("argon", "Argon", "gemini-4-argon"),
    ("hydrogen", "Hydrogen", "gemini-4-hydrogen"),
):
    add("antigravity", key, title, model, levels=LEVELS if key in ("helium", "neon") else LEVELS[:3])


def needs_opt_in(cfg):
    return any(cfg[k] in OPT_IN for k in ROLES)


def reported_ids(worker):
    model = worker["model"]
    if worker["instanceId"] == "claudeAgent" and model == "claude-haiku-4-5":
        return (model, "claude-haiku-4-5-20251001")
    return (model,)


def summary(cfg):
    return "   |   ".join(role.upper() + "  " + LABELS[cfg[role]] for role in ROLES)


def show(cfg):
    print(summary(cfg))
    for group, choices in GROUPS.items():
        print(group.ljust(24), "  ".join(effort + "=" + key + ("*" if key in OPT_IN else "")
                                               for effort, key in choices.items()))
    print("* requires --premium on run. Model availability depends on the account.")
    print(GROK_STATUS)
