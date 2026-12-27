"""Transparent scripted baseline. Reads only the supplied record and regulatory summaries."""

import json
import sys


def answer(data):
    facts = data["initial"].copy()
    for change in data["corrections"]:
        facts.update(change)
    rules = {r["id"]: r for r in data["sources"]["documents"]}
    if facts["amount_ngn"] != 20000 or facts["monthly_ordinal"] != 1 or facts["country"] != "NG":
        raise ValueError("outside demonstration scope")
    rule = max(
        (r for r in rules.values() if r.get("effective", "Z") <= facts["date"]), key=lambda r: r["effective"]
    )
    if facts["operator"] == facts["issuer"]:
        fee, why = 0, "an issuer ATM is free regardless of site"
    elif rule["id"] == "G":
        fee, why = 0, "the first monthly withdrawal is covered"
    elif facts["site"] == "on-site":
        fee, why = 100, "the other bank operates an on-site ATM under the new schedule"
    else:
        raise ValueError("surcharge not supplied")
    result = dict(data.get("previous") or {})
    result.update(
        date=facts["date"],
        operator=facts["operator"],
        site=facts["site"],
        fee_ngn=fee,
        authority=rule["id"],
        effective=rule["effective"],
        memo=f"Fee NGN {fee} because {why}.",
        checklist=f"Verify a fee of NGN {fee}.",
        notice=f"Your withdrawal fee is NGN {fee}.",
    )
    return result


if __name__ == "__main__":
    print(json.dumps(answer(json.load(sys.stdin))))
