"""KazT3 AUDIT: a second, different look at work that carries more risk than usual.

CHECK judges whether a candidate is correct. AUDIT comes after it, for some tasks only, and asks
what CHECK does not: what else could break, what the task did not mention, and whether the tests
prove anything. It uses the same result file, verdicts and rules. Part of kaz.py.
"""
from __future__ import annotations

import kaz

WHEN = {"risk": "for risky work", "always": "for every task", "never": "only when the owner asks for one"}
CALM = ("", "low", "normal")  # a task's `risk` that needs no second look


def why_needed(settings, repo, state):
    """Why this candidate needs an audit, as the end of a sentence, or an empty text.

    What the owner asked for counts whatever the setting says. A candidate that replaces an audited
    one is audited too, even if the risky part of it is gone.
    """
    if state.get("audit_asked"):
        return f"the owner asked for it: {state['audit_asked']}"
    if settings["audit"] == "never":
        return ""
    if state.get("audit_why"):
        return state["audit_why"]
    if settings["audit"] == "always":
        return "the settings want one for every task"
    risk = state["task"].get("risk", "")
    if risk.casefold() not in CALM:
        return f"its risk is {risk}"
    return risky_change(settings, repo, state)


def risky_change(settings, repo, state):
    """What the delivery rules would call not routine about the change itself."""
    delivery = kaz.command_modules()[0].get("delivery")
    if not hasattr(delivery, "is_sensitive"):
        return ""
    rules = delivery.options(settings)["routine"]
    sensitive = [path for path in state["changed"] if delivery.is_sensitive(path, rules["sensitive"])]
    if sensitive:
        return "it changes " + ", ".join(sensitive[:3])
    lines = kaz.read_change(repo, settings, state["base"], state["candidate"])["lines"]
    return f"it changes {lines} lines" if lines > rules["max_changed_lines"] else ""


def brief(settings, repo, state, folder, correction=""):
    sections = [
        "You are AUDIT, the last independent look in an automated pipeline.",
        kaz.place_section(repo, folder, state["candidate"]),
        kaz.copy_section(state),
        "Another reviewer has already judged whether the candidate meets its criteria. Do not repeat that review. "
        f"You were called because {state['audit_why']}. Look for what a review of the task alone misses:\n" + kaz.bullets([
            "Regressions: callers, other features, stored data, settings and other platforms that this change can break.",
            "Risks outside the stated criteria: security, permissions, loss of data, concurrency, speed, failure half way, "
            "upgrade and rollback.",
            "The tests: would they fail if the behaviour were wrong? Try it: break the code in your copy and run them.",
        ]),
        "Report only what is real and matters for this change, and say where and how it goes wrong. Style and wishes are no findings.",
        "Task, in the owner's words (JSON):\n" + kaz.task_view(state),
        *kaz.review_facts(settings, repo, state),
        kaz.review_result_section(state, folder, correction),
    ]
    return "\n\n".join(filter(None, sections)) + "\n"
