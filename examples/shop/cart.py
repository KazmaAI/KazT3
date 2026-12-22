"""Pocket Cart. Run with python cart.py 2500 to price a subtotal in cents."""
import json
from pathlib import Path
import sys


def total(cents):
    rules = json.loads(Path(__file__).with_name("shipping.json").read_text())
    return cents + (rules["standard"] if cents < rules["free_from"] else 0)


if __name__ == "__main__":
    print(total(int(sys.argv[1])))
