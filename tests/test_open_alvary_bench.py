"""Exercise the standalone benchmark in CI without Docker or paid inference."""

import subprocess
import sys
from pathlib import Path

STUDY_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "open-alvary-bench" / "after-the-update"


def test_atm_development_demo():
    folder = STUDY_DIR
    subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "test_demo"],
        cwd=folder,
        timeout=45,
        check=True,
    )


def test_release_evidence_matches_fresh_local_run(tmp_path):
    import json

    folder = STUDY_DIR
    stored = json.loads((folder / "evidence.json").read_text())
    examples = json.loads((folder / "example.json").read_text())
    for script in ("run.py", "controls.py"):
        subprocess.run(
            [sys.executable, "-B", script, str(tmp_path / script)],
            cwd=folder,
            check=True,
            timeout=45,
        )
    results = json.loads((tmp_path / "run.py/summary.json").read_text())
    assert results["benchmark"] == "OpenAlvaryBench"
    assert results["study"] == "After the Update"
    assert results["main_path_pass"]
    for actual, old in zip(results["rows"], stored["series"]["rows"], strict=True):
        for key in ("step", "state", "prior", "input", "answer", "errors"):
            assert actual[key] == old[key]
        assert old["reward"] == 1
        output = tmp_path / "run.py" / old["step"] / "output"
        record = json.loads((output / "decision.json").read_text())
        for doc in ("memo", "checklist", "notice"):
            record[doc] = (output / f"{doc}.txt").read_text()
        assert record == examples[old["state"]]
    checks = json.loads((tmp_path / "controls.py/controls.json").read_text())
    for actual, old in zip(checks, stored["controls"], strict=True):
        assert old["step"] == actual["control"]
        assert old["errors"] == actual["expected"]
        assert old["answer"] == actual["answer"]
        assert old["reward"] == int(not actual["expected"])
