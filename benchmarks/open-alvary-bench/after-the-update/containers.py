"""Materialise an independent Harbor task per step. No provider credentials in containers."""

import json
import shutil
import subprocess

from exercise import BENCHMARK, INSTRUCTION, ROOT, STUDY, encode
from verify import collect, grade

IMAGE = "python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14"
TASK = f"""schema_version = "1.4"
artifacts = ["/app/output/decision.json","/app/output/memo.txt","/app/output/checklist.txt","/app/output/notice.txt"]
[task]
name = "open-alvary/atm-development"
description = "Reconcile dated Nigerian ATM fee evidence across linked records."
authors = [{{name="Open Alvary"}}]
keywords = ["banking","development"]
[metadata]
benchmark = "{BENCHMARK}"
study = "{STUDY}"
study_number = 1
development_material = true
lawyer_reviewed = false
split = "development"
jurisdiction = "NG"
[environment]
cpus = 1
memory_mb = 512
[agent]
user = "candidate"
timeout_sec = 90.0
[verifier]
environment_mode = "separate"
timeout_sec = 90.0
"""
COMPOSE = """services:
  main:
    network_mode: none
"""
SAVE = """from pathlib import Path
import json,sys
record=json.load(sys.stdin)
for k in ("memo","checklist","notice"):
    Path("output/"+k+".txt").write_text(record.pop(k,""))
Path("output/decision.json").write_text(json.dumps(record))
"""
PROBE = """python - <<'PYNET'
from pathlib import Path
for net in Path('/sys/class/net').iterdir():
    if net.is_dir() and net.name != 'lo' and int((net / 'flags').read_text(),16) & 1:
        raise SystemExit('active external network interface: '+net.name)
if Path('/proc/net/route').read_text().splitlines()[1:]:
    raise SystemExit('unexpected IPv4 route')
if any(row.split()[-1] != 'lo' for row in Path('/proc/net/ipv6_route').read_text().splitlines()):
    raise SystemExit('unexpected IPv6 route')
print('No active external interfaces or routes')
PYNET
"""


def make_task(task, state, data, replay=None):
    env, sol, tests = [task / d for d in ("environment", "solution", "tests")]
    for folder in env, sol, tests:
        folder.mkdir(parents=True)
    (task / "task.toml").write_text(TASK)
    (task / "instruction.md").write_text(
        INSTRUCTION
        + "\nRead /app/input.json. Submit /app/output/decision.json with the six non-text fields and memo.txt, checklist.txt and notice.txt in the same folder.\n"
    )
    for folder in env, tests:
        (folder / "docker-compose.yaml").write_text(COMPOSE)
    (env / "Dockerfile").write_text(
        f"FROM {IMAGE}\nWORKDIR /app\nCOPY input.json .\nRUN useradd -m candidate && mkdir output && chown candidate output\n"
    )
    (env / "input.json").write_text(encode(data))
    (sol / "save.py").write_text(SAVE)
    if replay is None:
        shutil.copyfile(ROOT / "candidate.py", sol / "candidate.py")
        cmd = "python /solution/candidate.py < input.json"
    else:
        (sol / "reply.json").write_text(encode(replay))
        cmd = "cat /solution/reply.json"
    (sol / "solve.sh").write_text(
        "#!/bin/sh\nset -eu\n"
        + PROBE
        + "test ! -e /tests/verify.py\ncd /app\n"
        + cmd
        + " | python /solution/save.py\n"
    )
    (tests / "Dockerfile").write_text(
        f"FROM {IMAGE}\nWORKDIR /app\nCOPY . /tests/\nRUN chmod +x /tests/test.sh\n"
    )
    shutil.copyfile(ROOT / "verify.py", tests / "verify.py")
    (tests / "test.sh").write_text("#!/bin/sh\nset -eu\n" + PROBE + f"python /tests/verify.py {state}\n")
    for path in sol / "solve.sh", tests / "test.sh":
        path.chmod(0o755)


def trial(folder, state, data, replay=None):
    task = folder / "atm-development"
    make_task(task, state, data, replay)
    with (folder / "harbor.log").open("w") as log:
        subprocess.run(
            [
                "harbor",
                "run",
                "-p",
                str(task),
                "-a",
                "oracle",
                "-o",
                str(folder / "jobs"),
                "--job-name",
                "trial",
                "-n",
                "1",
                "-y",
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=420,
            check=True,
        )
    [result] = list((folder / "jobs/trial").glob("*/result.json"))
    details = json.loads(result.read_text())
    if (
        details.get("exception_info")
        or details.get("verifier_result") is None
        or details.get("verifier_environment_mode") != "separate"
        or not details.get("reward_valid")
    ):
        raise RuntimeError(f"Harbor failed, inspect {result}")
    root = result.parent
    reward = json.loads((root / "verifier/reward.json").read_text())
    shutil.copytree(root / "artifacts/app/output", folder / "output")
    output = collect(folder / "output")
    if reward["reward"] != int(not grade(state, output)) or (replay is not None and replay != output):
        raise RuntimeError("Unexpected verifier result or altered handoff")
    return output
