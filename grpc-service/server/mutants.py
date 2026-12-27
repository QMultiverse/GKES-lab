"""
Mutation testing switches for the gRPC server (stage 3 phase 3d; the list: mutation/mutants.json).

A mutant is a small, deliberate bug, on only when the LAB_MUTANT environment variable names it exactly, and only
during a mutation run (.\\run.ps1 mutation, the lab-mutation job). Unknown names and the consumer's mutants
leave the server as it is. The server says loudly at start-up when a mutant is on.
"""

import json
import os
from pathlib import Path

LIST = Path(__file__).resolve().parents[2] / "mutation" / "mutants.json"


def known(component="grpc", path=LIST):
    try:
        mutants = json.loads(Path(path).read_text(encoding="utf-8"))["mutants"]
    except (OSError, ValueError, KeyError):
        return set()
    return {m["id"] for m in mutants if m["component"] == component}


def active(environ=os.environ, path=LIST):
    """The gRPC mutant switched on, or None."""
    name = (environ.get("LAB_MUTANT") or "").strip()
    return name if name and name in known("grpc", path) else None


ACTIVE = active()


def on(name):
    return ACTIVE == name
