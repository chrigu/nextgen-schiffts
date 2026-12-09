"""Command-line interface. Placeholder until step 7 of PLAN.md."""

import argparse

from schiffts import __version__


def main(argv=None):
    ap = argparse.ArgumentParser(prog="schiffts", description="Rain now and forecast for one place.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.parse_args(argv)
    print("schiffts: not implemented yet")
    return 0
