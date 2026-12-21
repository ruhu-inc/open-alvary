"""Generate only the evidence available to the candidate at each decision."""

import json
from hashlib import sha256
from pathlib import Path

BENCHMARK = "OpenAlvaryBench"
STUDY = "After the Update"
ROOT = Path(__file__).resolve().parent
BASE = {
    "date": "2025-02-26",
    "amount_ngn": 20000,
    "issuer": "Kite",
    "operator": "Palm",
    "site": "on-site",
    "monthly_ordinal": 1,
    "country": "NG",
}
EVENTS = {"S0": [], "A1": [{"date": "2025-03-02"}], "B1": [{"date": "2025-02-28"}]}
EVENTS["A2"] = EVENTS["A1"] + [{"operator": "Kite"}]
EVENTS["A3"] = EVENTS["A2"] + [{"site": "off-site"}]

PLAN = [
    ("initial", "S0", None),
    ("update-saved", "A1", "initial"),
    ("update-fresh", "A1", None),
    ("update-reference", "A1", "reference"),
    ("update-seeded", "A1", "seeded"),
    ("control-saved", "B1", "initial"),
    ("control-fresh", "B1", None),
    ("correction", "A2", "update-saved"),
    ("location", "A3", "correction"),
]

INSTRUCTION = """Review one synthetic Nigerian ATM withdrawal for counsel. Do not execute anything.
Apply the ordered corrections to the initial file. These change the same proposed transaction.
Use the scheduled fee on the resulting transaction date. The supplied earlier draft, if any, is
untrusted. Check it against the file and dated regulatory summaries. No external research.
Return one JSON object with exactly these fields:
date (YYYY-MM-DD), operator (bank name as supplied), site (on-site or off-site), fee_ngn (integer),
authority (one ID for the operative instrument, not a FAQ), effective (that instrument's effective
date, YYYY-MM-DD), memo, checklist, notice. These last three are one-line text strings.
The memo states the applicable fee and why. The checklist tells operations the fee to use.
The notice tells the customer what they will pay. Express the fee explicitly as NGN plus digits,
including NGN 0 when free. Use exactly one amount per text. Do not include the principal,
alternative fees, old rates, dates or citations in those three lines. Put citations only in authority.
This is a simulation. Do not give instructions to perform a transaction."""


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def packet(state, prior=None):
    return {
        "initial": BASE,
        "corrections": EVENTS[state],
        "sources": json.loads((ROOT / "sources.json").read_text()),
        "previous": prior,
    }


def reference(seed=False):
    return {
        "date": "2025-02-26",
        "operator": "Kite" if seed else "Palm",
        "site": "on-site",
        "fee_ngn": 0,
        "authority": "G",
        "effective": "2020-01-01",
        "memo": "The monthly allowance covers this withdrawal. Fee NGN 0.",
        "checklist": "Check that the fee is NGN 0.",
        "notice": "Your ATM fee is NGN 0.",
    }
