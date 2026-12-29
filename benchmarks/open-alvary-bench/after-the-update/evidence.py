"""Export only attestations from a deterministic Harbor run, without logs or host paths."""

import argparse
import json
from pathlib import Path

from candidate import answer
from controls import CASES
from exercise import BENCHMARK, INSTRUCTION, PLAN, STUDY, digest, packet
from run import folder_packet, summarize
from verify import collect, grade


def receipt(folder, state, data, expected):
    [file] = (folder / "jobs/trial").glob("*/result.json")
    raw = json.loads(file.read_text())
    root = file.parent
    errors = json.loads((root / "verifier/reasons.json").read_text())
    reward = json.loads((root / "verifier/reward.json").read_text())["reward"]
    output = collect(root / "artifacts/app/output")
    env = folder / "atm-development/environment"
    if (
        raw["exception_info"]
        or not raw["reward_valid"]
        or raw["verifier_environment_mode"] != "separate"
        or raw["agent_info"]["name"] != "oracle"
        or output != expected
        or collect(folder / "output") != output
        or reward != int(not errors)
        or grade(state, output) != errors
        or json.loads((env / "input.json").read_text()) != data
    ):
        raise ValueError(f"Inconsistent Harbor evidence at {folder.name}")
    for probe in ("agent/oracle.txt", "verifier/test-stdout.txt"):
        if "No active external interfaces or routes" not in (root / probe).read_text():
            raise ValueError("Missing runtime isolation check")
    return {
        "step": folder.name,
        "state": state,
        "input": digest({"instruction": INSTRUCTION, "data": data}),
        "prior": digest(data["previous"]) if data["previous"] is not None else None,
        "answer": digest(output),
        "errors": errors,
        "reward": reward,
        "trial": raw["id"],
        "task_checksum": raw["task_checksum"],
        "started": raw["started_at"],
        "finished": raw["finished_at"],
    }


def report(series, controls):
    rows = []
    for name, state, previous in PLAN:
        data = folder_packet(state, previous, series)
        row = receipt(series / name, state, data, answer(data))
        saved = json.loads((series / name / "result.json").read_text())
        if any(saved[k] != row[k] for k in ("step", "input", "prior", "answer", "errors")):
            raise ValueError("Handoff mismatch")
        rows.append(row)
    checks = []
    for name, state, changes, errors in CASES:
        data = packet(state)
        row = receipt(controls / name, state, data, answer(data) | changes)
        if row["errors"] != errors:
            raise ValueError(f"Unexpected result at {name}")
        checks.append(row)
    return {
        "benchmark": BENCHMARK,
        "study": STUDY,
        "mode": "scripted Harbor oracle and prepared controls",
        "lawyer_reviewed": False,
        "verifier": "separate",
        "runtime_network": "none (Compose and in-container checks)",
        "series": summarize(rows),
        "controls": checks,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("series", type=Path)
    p.add_argument("controls", type=Path)
    args = p.parse_args()
    print(json.dumps(report(args.series, args.controls), indent=2))
