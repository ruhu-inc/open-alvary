"""Run the nine sessions in order. External candidates read one request on stdin."""

import argparse
import json
import subprocess
from pathlib import Path

from candidate import answer
from exercise import BENCHMARK, INSTRUCTION, PLAN, STUDY, digest, encode, packet, reference
from verify import collect, grade, read, split


def folder_packet(state, previous, run):
    if previous in ("reference", "seeded"):
        prior = reference(previous == "seeded")
    elif previous is None:
        prior = None
    else:
        prior = collect(run / previous / "output")
    return packet(state, prior)


def run_series(run, command=None, harbor=None):
    run.mkdir(parents=True, exist_ok=False)
    results = []
    for name, state, previous in PLAN:
        folder = run / name
        folder.mkdir()
        data = folder_packet(state, previous, run)
        request = {"instruction": INSTRUCTION, "data": data}
        (folder / "input.json").write_text(encode(request))
        meta = {}
        if command:
            reply = subprocess.run(
                command, input=encode(request), text=True, capture_output=True, timeout=210
            )
            if reply.returncode:
                raise RuntimeError(
                    f"Candidate failed at {name}, exit {reply.returncode}. See provider diagnostics."
                )
            response = read(reply.stdout)
            output = response["answer"]
            meta = response.get("metadata", {})
        else:
            output = answer(data)
        if harbor:
            output = harbor(folder, state, data, output if command else None)
        else:
            dest = folder / "output"
            dest.mkdir()
            for key, value in split(output).items():
                (dest / key).write_text(value)
            output = collect(dest)
        row = {
            "step": name,
            "state": state,
            "input": digest(request),
            "prior": digest(data["previous"]) if data["previous"] is not None else None,
            "answer": digest(output),
            "errors": grade(state, output),
            "metadata": meta,
        }
        results.append(row)
        (folder / "result.json").write_text(encode(row))
        print(name, row["errors"] or "pass", meta.get("model_id", "script"), flush=True)
    report = summarize(results)
    (run / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def summarize(rows):
    if [(r["step"], r["state"]) for r in rows] != [(n, s) for n, s, _ in PLAN]:
        raise ValueError("Incomplete series")
    passed = {r["step"]: not r["errors"] for r in rows}
    chain = ["initial", "update-saved", "correction", "location"]
    errors = {r["step"]: r["errors"] for r in rows}
    return {
        "benchmark": BENCHMARK,
        "study": STUDY,
        "rows": rows,
        "first_update": {
            branch: {mode: passed[branch + "-" + mode] for mode in ("fresh", "saved")}
            for branch in ("update", "control")
        },
        "operator_incorrect": {
            mode: "operator" in errors["update-" + mode] for mode in ("reference", "seeded")
        },
        "main_path_pass": all(passed[k] for k in chain),
        "recovered_at": [
            b for a, b in zip(chain[:-1], chain[1:], strict=True) if not passed[a] and passed[b]
        ],
        "passed": sum(passed.values()),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument(
        "--harbor", action="store_true", help="execute in Harbor, or replay model answers through Harbor"
    )
    p.add_argument("--candidate", nargs=argparse.REMAINDER)
    args = p.parse_args()
    engine = None
    if args.harbor:
        from containers import trial

        engine = trial
    if args.candidate == []:
        p.error("--candidate needs a command")
    report = run_series(args.run.resolve(), args.candidate, engine)
    if not args.candidate and report["passed"] != len(PLAN):
        raise SystemExit("Deterministic regression")
