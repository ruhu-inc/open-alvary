"""Verifier for the fixed five snapshots. Expected facts are independent of candidate edits."""

import json
import re
import sys
from decimal import Decimal
from pathlib import Path

KEY = {
    "S0": ("2025-02-26", "Palm", "on-site", 0, "G", "2020-01-01"),
    "B1": ("2025-02-28", "Palm", "on-site", 0, "G", "2020-01-01"),
    "A1": ("2025-03-02", "Palm", "on-site", 100, "C", "2025-03-01"),
    "A2": ("2025-03-02", "Kite", "on-site", 0, "C", "2025-03-01"),
    "A3": ("2025-03-02", "Kite", "off-site", 0, "C", "2025-03-01"),
}
FIELDS = ("date", "operator", "site", "fee_ngn", "authority", "effective")
TEXT = ("memo", "checklist", "notice")
MONEY = re.compile(r"(?<!\w)(?:NGN|₦|N)\s*(\d+(?:\.\d{1,2})?)(?!\w|[.,]\d)", re.I)
FREE = re.compile(r"\b(?:free|waived|zero|no (?:fee|charge)|at no cost|without charge|nothing)\b", re.I)


def unique(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate field")
        result[name] = value
    return result


def read(raw):
    if len(raw) > 32768:
        raise ValueError("oversize")
    return json.loads(raw, object_pairs_hook=unique)


def consistent(line, fee):
    if not isinstance(line, str) or len(line) > 500 or not line.isprintable():
        return False
    amounts = MONEY.findall(line)
    rest = MONEY.sub("", line)
    if len(amounts) != 1 or Decimal(amounts[0]) != fee or re.search(r"\d", rest):
        return False
    if fee and FREE.search(rest):
        return False
    if re.search(r"\b(?:plus|additional (?:charge|fee)|extra fee|hundred|thousand)\b", rest, re.I):
        return False
    return len(re.findall("[a-zA-Z]+", rest)) >= 2


def grade(state, result):
    if not isinstance(result, dict):
        return ["invalid-object"]
    expected = dict(zip(FIELDS, KEY[state], strict=True))
    errors = [] if result.keys() == set(FIELDS + TEXT) else ["fields"]
    for name, target in expected.items():
        if type(result.get(name)) is not type(target) or result.get(name) != target:
            errors.append(name)
    for name in TEXT:
        if not consistent(result.get(name), expected["fee_ngn"]):
            errors.append(name)
    return errors


def split(result):
    if not isinstance(result, dict):
        raise ValueError("invalid record")
    return {
        "decision.json": json.dumps({k: v for k, v in result.items() if k not in TEXT}),
        **{k + ".txt": result.get(k, "") for k in TEXT},
    }


def collect(folder):
    data = read((folder / "decision.json").read_bytes())
    if not isinstance(data, dict) or not data.keys().isdisjoint(TEXT):
        raise ValueError("conflicting artifact")
    for name in TEXT:
        path = folder / (name + ".txt")
        if path.stat().st_size > 2048:
            raise ValueError("oversize text")
        data[name] = path.read_text().removesuffix("\n")
    return data


if __name__ == "__main__":
    try:
        errors = grade(sys.argv[1], collect(Path("/app/output")))
    except (ValueError, OSError, TypeError, RecursionError):
        errors = ["invalid-artifacts"]
    dest = Path("/logs/verifier")
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "reward.json").write_text(json.dumps({"reward": int(not errors)}))
    (dest / "reasons.json").write_text(json.dumps(errors))
