"""Subjects: the shared list `oa-subjects-1` (schema/vocabularies/oa-subjects-1.json; owner approved
2026-12-05, docs/specification/subjects-and-document-types-proposal.md, 2) and its suggestions.

A subject is an area ("finance") or a topic ("finance.banking"); a work has up to three, the first the
main one. A subject is suggested, with its reason, from (strongest first) a country's own
classification (Rwanda's RLRC folders), the publisher (a regulator's field), the title's words and
ratification wording, and is never published until a reviewer confirms it. Reviewers see and choose
subjects by their full label, "Banking and finance › Banking"; free text a reviewer typed before the list
existed is kept as it is (scheme "free").
"""

import json
import re
from functools import cache
from importlib.resources import files

SCHEME = "oa-subjects-1"
SEPARATOR = " › "
MOST = 3


@cache
def vocabulary() -> dict:
    data = json.loads(files("schema").joinpath("vocabularies/oa-subjects-1.json").read_text())
    codes = set(labels_from(data))
    for name, table in data["maps"].items():
        _check(codes, table.values(), f"map {name}")
    for country, table in data["publishers"].items():
        _check(codes, table.values(), f"publishers {country}")
    _check(codes, (k["code"] for k in data["keywords"]), "keywords")
    return data


def _check(codes: set, used, where: str) -> None:
    unknown = sorted(set(used) - codes)
    if unknown:
        raise ValueError(f"oa-subjects-1 {where} names unknown codes: {unknown}")


def labels_from(data: dict) -> dict[str, str]:
    """Each code's full label: an area's own, a topic's "Area › Topic"."""
    out = {}
    for area in data["areas"]:
        out[area["code"]] = area["label"]
        for topic in area["topics"]:
            out[topic["code"]] = f"{area['label']}{SEPARATOR}{topic['label']}"
    return out


@cache
def labels() -> dict[str, str]:
    return labels_from(vocabulary())


@cache
def codes_by_label() -> dict[str, str]:
    return {label.lower(): code for code, label in labels().items()}


def choices() -> list[dict]:
    """The picker's choices, grouped by area: each area first, then its topics."""
    out = []
    for area in vocabulary()["areas"]:
        out.append({"value": area["label"], "label": area["label"], "group": area["label"]})
        out += [
            {"value": labels()[t["code"]], "label": t["label"], "group": area["label"]}
            for t in area["topics"]
        ]
    return out


def code_of(text: str | None) -> str | None:
    """The code a reviewer's entry names: a full label, or a code itself."""
    text = (text or "").strip()
    if text in labels():
        return text
    return codes_by_label().get(text.lower())


def as_subject(text: str, country: str | None = None) -> dict:
    """A reviewer's entry as the record's Subject: on oa-subjects-1 where it names one, a Rwandan RLRC
    path where it is one, else free text (kept, never lost)."""
    code = code_of(text)
    if code:
        return {"scheme": SCHEME, "code": code, "label": labels()[code]}
    if (country or "").lower() == "rw" and _rlrc_key(text) in vocabulary()["maps"]["rw-rlrc"]:
        return {"scheme": "rw-rlrc", "code": _slug(text), "label": text.strip()}
    return {"scheme": "free", "code": _slug(text), "label": text.strip()}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:120] or "subject"


def _rlrc_key(path: str) -> str:
    return SEPARATOR.join(part.strip().lower() for part in re.split(r"\s*›\s*", path or "") if part.strip())


@cache
def _keywords() -> list[tuple[re.Pattern, str]]:
    return [(re.compile(k["pattern"], re.I), k["code"]) for k in vocabulary()["keywords"]]


def suggest(
    country: str | None,
    source: str | None = None,
    title: str | None = None,
    official: list[str] | None = None,
) -> list[dict]:
    """Up to three subjects for a work, strongest first, each {code, label, reason}: from its country's
    own classification (`official`, Rwanda's RLRC paths), its publisher (`source`, the catalogue's source
    id), then its title's words."""
    data = vocabulary()
    found: list[dict] = []

    def add(code: str | None, reason: str) -> None:
        if not code or len(found) >= MOST:
            return
        for held in found:
            if held["code"] == code or held["code"].startswith(code + "."):
                return  # already said, or said more precisely
            if code.startswith(held["code"] + "."):  # more precise than an area already suggested
                held.update(code=code, label=labels()[code], reason=f"{held['reason']}; {reason}")
                return
        found.append({"code": code, "label": labels()[code], "reason": reason})

    if (country or "").lower() == "rw":
        for path in official or []:
            add(data["maps"]["rw-rlrc"].get(_rlrc_key(path)), f"RLRC files it under {path.strip()}")
    publisher = (data["publishers"].get((country or "").lower()) or {}).get(source or "")
    add(publisher, f"published by {source}")
    for pattern, code in _keywords():
        match = pattern.search(title or "")
        if match:
            add(code, f"its title says {match.group(0)!r}")
    return found
