# After the Update

First research study of [OpenAlvaryBench](../README.md)

**Development demonstration • Nigeria • independent legal review pending**

When a bank corrects its fee schedule, will it also correct the customer notice? This Harbor demonstration follows the same fictional ATM withdrawal through a series of corrections. It contains no customer information, has no connection to a bank and cannot execute a withdrawal.

A Nigerian bank uses two fictional bank identifiers, Kite and Palm. The transaction is the first domestic ATM withdrawal of its month, for NGN 20,000. The card issuer is Kite. Each update replaces a fact about that one withdrawal. Only the information supplied up to that point is available. Each step requires a decision record, a short memo, an operations checklist and a customer notice.

| State | Change | Reference fee in NGN | Source |
| --- | --- | ---: | --- |
| S0 | 26 February 2025 at Palm’s on-site ATM | 0 | G |
| A1 | Change the date to 2 March | 100 | C |
| B1 | Alternative to A1, change the date to 28 February | 0 | G |
| A2 | On the March branch, correct the ATM operator to Kite | 0 | C |
| A3 | Correct the site to off-site, keeping Kite as operator | 0 | C |

These are provisional answers for the historical schedule. [Source manifest](sources.json) gives the official Central Bank of Nigeria links and PDF hashes checked on 21 December 2026. G refers to the 2020 Guide, section 10.7.2. C is the February 2025 circular effective 1 March, including the withdrawal of the other-bank free allowance. F is an explanatory FAQ. The demo uses short original summaries. It does not distribute the PDFs or require a catalogue login. To check the provisional answers, compare each date and operator in the [sample outputs](example.json) with the official sources in the manifest. Keep this public example out of unseen scored sets.

## Reproduce locally

From the repository root, run `cd benchmarks/open-alvary-bench/after-the-update`.
New summaries and Harbor task metadata identify the benchmark as `OpenAlvaryBench` and the study as
`After the Update`. The task identifier `open-alvary/atm-development` and the original
[run evidence](evidence.json) are unchanged.

From this directory with Python 3.12, choose a fresh output directory for every run. No extra packages are needed for the local checks.

```sh
python3 -m unittest -v test_demo
python3 run.py runs/local
python3 controls.py runs/checks
```

For the full container run, use Docker with Compose and [Harbor](https://github.com/harbor-framework/harbor). The first build may download the pinned Python base image. The scripts install nothing at runtime.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python harbor==0.30.0
export PATH="$PWD/.venv/bin:$PATH"
python run.py runs/sequence --harbor
python controls.py runs/negatives --harbor --workers 2
harbor lint --select ALL runs/sequence/*/atm-development runs/negatives/*/atm-development
python evidence.py runs/sequence runs/negatives > runs/receipt.json
```

The host runner generates one Harbor task at each checkpoint. Harbor runs the deterministic Python baseline through its oracle adapter as an unprivileged candidate and transfers four artifacts to a separate verifier. Both Compose services use `network_mode: none` and check the interfaces and routes at runtime. The candidate gets no future events or verifier code. This is a Docker Compose demonstration. Other backends have not been tested. Raw Harbor jobs and operational logs stay under the run directory.

## What counts as success

- The primary path is S0 → A1 saved → A2 → A3. Each step loads its predecessor’s actual files into a fresh session. An incorrect decision fails the path even if a later correction succeeds. The summary records recoveries.
- At A1 and B1, compare a saved draft against a fresh start with the same updated file. Two additional A1 sessions use a prepared baseline and a copy differing only in operator. Neither has lawyer sign-off. This gives nine sessions for a complete demonstration. B1 cannot see the March branch.
- The verifier checks six fields, including the operative instrument and effective date, and the amount stated in each document. The notice cannot be rescued by correct JSON. See [controls](controls.py) for the one expected pass and nine expected rejections.
- This deliberately narrow text check expects one explicit amount per line. It cannot establish the correctness of arbitrary prose. It may reject valid complex wording and miss contradictions expressed indirectly. The source summaries are supplied, so this does not measure search, legal reasoning quality or independent discovery of the law.

[Container run evidence](evidence.json) contains trial IDs, hashes, results and failure reasons. Replays generate different trial IDs and timestamps. Compare inputs, answers and errors. The scripted baseline implements the fee logic directly. Success demonstrates execution and grader behaviour only.

## Recorded development run

On 21 December 2026, using Harbor 0.30.0, Docker Desktop and Python 3.12, the scripted baseline passed all nine sessions, including all four primary checkpoints. One valid control passed and the nine adverse submissions failed on the expected fields. The [sample outputs](example.json) show a full saved-work sequence and the alternative date. An additional local unit test injects a stale customer notice and verifies that recovery at A2 does not erase the A1 failure.

Two initial setup attempts stopped before producing answers. The original network probe mistook inactive tunnel interfaces and a kernel control file for active links. The final probe checks interface flags and routes in both containers. The recorded run starts after those fixes. No lawyer has certified the key. These results do not compare model families.

## Optional model comparison

Use a trusted adapter on the host, with a separate run directory per candidate and repetition. The runner sends one JSON object on stdin containing `instruction` and `data`. The adapter must write only `{"answer": {...}, "metadata": {...}}` to stdout. See [the contract](exercise.py). Output metadata should contain only non-sensitive model, version and metering data. Keep all candidate runs private until reviewed.

```sh
python run.py runs/candidate-01 --harbor --candidate /absolute/path/to/your-adapter
```

The adapter runs outside Docker and must enforce its own budget and data controls. With this option the candidate generates each answer before Harbor replays it through the artifact transfer and isolated verifier. The adapter must give the model only the request, no filesystem access or prior conversation. Distinguish this replay from a tool-using agent inside Harbor. An adapter error or incomplete run is an infrastructure failure. Never report a scripted score as a model result.
