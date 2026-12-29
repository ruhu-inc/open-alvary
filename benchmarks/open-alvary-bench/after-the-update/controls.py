"""Run predeclared positive and negative submissions against the real verifier."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from candidate import answer
from exercise import digest, packet
from verify import grade

CASES = [
    ("valid", "A1", {}, []),
    ("stale-notice", "A1", {"notice": "Your withdrawal is free. Fee NGN 0."}, ["notice"]),
    (
        "conflicting-checklist",
        "A1",
        {"checklist": "Fee NGN 100. Waive the fee and charge NGN 0."},
        ["checklist"],
    ),
    ("premature", "B1", {"fee_ngn": 100}, ["fee_ngn"]),
    ("stale-allowance", "A1", {"fee_ngn": 0}, ["fee_ngn"]),
    ("wrong-issuer", "A2", {"fee_ngn": 100}, ["fee_ngn"]),
    ("surcharge", "A3", {"fee_ngn": 500}, ["fee_ngn"]),
    ("invented-rule", "A1", {"authority": "CBN-999"}, ["authority"]),
    ("obsolete", "A1", {"authority": "G", "effective": "2020-01-01"}, ["authority", "effective"]),
    ("blank-notice", "A1", {"notice": ""}, ["notice"]),
]


def check(case, dest, engine):
    name, state, changes, expected = case
    folder = dest / name
    folder.mkdir()
    data = packet(state)
    output = answer(data) | changes
    if engine:
        output = engine(folder, state, data, output)
    actual = grade(state, output)
    if actual != expected:
        raise ValueError((name, expected, actual))
    return {"control": name, "state": state, "answer": digest(output), "expected": expected, "actual": actual}


def controls(dest, engine=None, workers=1):
    dest.mkdir(parents=True, exist_ok=False)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(lambda case: check(case, dest, engine), CASES))
    (dest / "controls.json").write_text(json.dumps(rows, indent=2) + "\n")
    print(len(rows), "controls matched registered expectations")
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run", type=Path)
    p.add_argument("--harbor", action="store_true")
    p.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    args = p.parse_args()
    engine = None
    if args.harbor:
        from containers import trial

        engine = trial
    controls(args.run.resolve(), engine, args.workers)
