"""The oldest Python this tool runs on. This is the one place that says so.

Written so that any Python 3 can load it. The launcher runs it (`python -I minimum.py`): it says
nothing and ends with 0 when the version is fine, else it prints one sentence and ends with 1.
"""
import sys

MINIMUM_PYTHON = (3, 12)


def problem(version=None):
    """What to tell the user, or an empty text when this Python will do."""
    version = tuple(version or sys.version_info)[:2]
    if version >= MINIMUM_PYTHON:
        return ""
    return "KazT3 needs Python %d.%d or newer, and this is Python %d.%d." % (MINIMUM_PYTHON + version)


if __name__ == "__main__":
    if problem():
        print(problem())
        sys.exit(1)
