"""The local golden check (G2 of docs/architecture/structure-rules-new-jurisdictions-plan.md).

A fixed corpus of about 4,800 texts is kept in private-staging/structure-golden/ (gitignored: official texts
never enter the repository). Before every structure-rules commit it is built again and must give the same rows
as the baseline recorded before the first change, byte for byte. It needs no database and no network.

    # once: choose and download the corpus from a whole-corpus baseline (workbench.structure_check), with
    # ALVARY_REVIEW_COLLECTIONS naming the live collections
    python -m workbench.admin structure-check golden-fetch <baseline> --to private-staging/structure-golden
    # before each commit
    python -m workbench.admin structure-check golden private-staging/structure-golden --out after.jsonl
    python -m workbench.admin structure-check compare private-staging/structure-golden/baseline.jsonl after.jsonl

The corpus (G2):
- the calibration samples in private-staging/structure-samples/, each read by its family's rules;
- the local Rwandan texts in private-staging/rw/collection/;
- every live document of the rules ids with up to SMALL documents;
- PER_ID documents of each larger id, by a fixed seed, stratified: the longest, amending texts, texts with
  schedules, texts with printed contents, then the rest at random.

The texts are built from their machine readings, without the reviewers' pages, as filed or as their confirmed
type gave them in the baseline: a fixed input, so any difference comes from the code. The reviewers' pages
are the cloud check's (G3)."""

import json
import os
import random
import re
import shutil
from collections.abc import Iterator
from pathlib import Path

from workbench import content, publication, serialize, structure

SEED = 20261214
SMALL = 501
PER_ID = 500
STRATUM = 100
AMENDING = re.compile(r"amend|modif|alter|rihindura|ihindura", re.I)
SAMPLES = Path("private-staging/structure-samples")
RWANDA = Path("private-staging/rw/collection")

# Each calibration sample's rules and language (its folder: <family>/<slug>).
SAMPLE_RULES = {
    "ao/lei-22-11-proteccao-dados": ("ao-lei-1", "pt"),
    "au/african-charter-en": ("au-treaty-1", "en"),
    "au/african-charter-fr": ("au-treaty-1", "fr"),
    "au/court-protocol-en": ("au-treaty-1", "en"),
    "au/court-protocol-fr": ("au-treaty-1", "fr"),
    "au/court-protocol-pt": ("au-treaty-1", "pt"),
    "au/malabo-convention-en": ("au-treaty-1", "en"),
    "au/malabo-convention-fr": ("au-treaty-1", "fr"),
    "au/malabo-convention-pt": ("au-treaty-1", "pt"),
    "bf/loi-001-2021-an-donnees-personnelles": ("bf-loi-1", "fr"),
    "ci/loi-2013-450": ("ci-loi-1", "fr"),
    "cm/law-2024-017-personal-data-en": ("cm-law-1", "en"),
    "cm/law-2024-017-personal-data-fr": ("cm-law-1", "fr"),
    "cv/bo-2021-028-lei-121-ix-2021-dados-pessoais": ("cv-lei-1", "pt"),
    "ecowas/a-sa-1-01-10-data-protection-en": ("ecowas-act-1", "en"),
    "ecowas/directive-c-dir-1-08-11-cybercrime-en": ("ecowas-directive-1", "en"),
    "ecowas/directive-c-dir-3-7-26-open-data-pt": ("ecowas-directive-1", "pt"),
    "ecowas/regulation-c-reg-3-7-26-roaming-en": ("ecowas-regulation-1", "en"),
    "ecowas/regulation-c-reg-3-7-26-roaming-fr": ("ecowas-regulation-1", "fr"),
    "ke/data-protection-act-2019": ("ke-act-1", "en"),
    "mz/lei-13-2026-seguranca-cibernetica-br-123": ("mz-lei-1", "pt"),
    "ohada/auscgie-2014-fr": ("ohada-uniform-act-1", "fr"),
    "sn/loi-2008-08-transactions-electroniques": ("sn-loi-1", "fr"),
    "sn/loi-2008-12-donnees-personnelles": ("sn-loi-1", "fr"),
}


def size(row: dict) -> int:
    return sum((row.get("counts") or {}).values())


def select(baseline: dict[str, dict], seed: int = SEED) -> dict[str, list[str]]:
    """The live documents of the corpus by rules id: all of a small id's, PER_ID of a larger one's."""
    by_rules: dict[str, list[dict]] = {}
    for row in baseline.values():
        if row.get("rules") and "failed" not in row:
            by_rules.setdefault(row["rules"], []).append(row)
    chosen = {}
    for rules_id, rows in sorted(by_rules.items()):
        rows.sort(key=lambda r: r["id"])
        if len(rows) <= SMALL:
            chosen[rules_id] = [r["id"] for r in rows]
            continue
        pick = random.Random(f"{seed}:{rules_id}")
        taken: list[str] = []

        def take(candidates, count, ordered=False, _taken=taken, _pick=pick):
            left = [r["id"] for r in candidates if r["id"] not in _taken]
            _taken.extend(left[:count] if ordered else _pick.sample(left, min(count, len(left))))

        take(sorted(rows, key=lambda r: (-size(r), r["id"])), STRATUM, ordered=True)
        take([r for r in rows if AMENDING.search(r["id"])], STRATUM)
        take([r for r in rows if (r.get("counts") or {}).get("schedule")], STRATUM)
        take([r for r in rows if (r.get("counts") or {}).get("contents")], STRATUM)
        take(rows, PER_ID - len(taken))
        chosen[rules_id] = sorted(taken)
    return chosen


def keep(path: Path, reading: dict) -> None:
    """Write a reading whole or not at all, so a fetch cut short leaves no half file to be taken as kept."""
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(reading, ensure_ascii=False))
    partial.replace(path)


def local_library(rwanda: Path):
    """The library of the local Rwandan texts alone: a library takes its further collections from
    ALVARY_REVIEW_COLLECTIONS when it is made, which during a fetch names the live places."""
    saved = os.environ.get("ALVARY_REVIEW_COLLECTIONS")
    os.environ["ALVARY_REVIEW_COLLECTIONS"] = str(rwanda)
    try:
        return content.Library()
    finally:
        if saved is None:
            del os.environ["ALVARY_REVIEW_COLLECTIONS"]
        else:
            os.environ["ALVARY_REVIEW_COLLECTIONS"] = saved


def fetch(
    baseline: dict[str, dict], to: Path, library=None, rwanda: Path = RWANDA, samples: Path = SAMPLES
) -> dict:
    """Copy the corpus's readings and documents into `to`, with each live document of the type the baseline
    built it as. Returns the counts by rules id."""
    library = library or content.Library()
    (to / "readings").mkdir(parents=True, exist_ok=True)
    chosen = select(baseline)
    entries = []
    for rules_id, ids in chosen.items():
        for act_id in ids:
            act = library.act(act_id)
            kept = to / "readings" / f"{act_id}.reading.json"
            if not kept.exists():  # a fetch cut short goes on where it stopped
                keep(kept, library.reading(act_id))
            typed = {**act, "document_type": baseline[act_id].get("built_type") or act.get("document_type")}
            entries.append({"id": act_id, "set": f"live:{rules_id}", "document": typed})
    local = local_library(rwanda) if (rwanda / "manifest.json").exists() else None
    if local is not None:
        for listed in sorted(local.documents(), key=lambda d: d["id"]):
            if not listed["id"].startswith("rw"):
                continue  # the library also lists the first collection's Nigerian texts
            name = f"local-rw:{listed['id']}"  # its own name: the live copy of an id may differ
            keep(to / "readings" / f"{name.replace(':', '--')}.reading.json", local.reading(listed["id"]))
            entries.append({"id": name, "set": "local-rw", "document": local.act(listed["id"])})
    for folder, (rules_id, language) in sorted(SAMPLE_RULES.items()):
        source = samples / folder
        if (source / "layout.json").exists():
            target = to / "samples" / folder
            target.mkdir(parents=True, exist_ok=True)
            for name in ("layout.json", "ocr.json"):
                shutil.copyfile(source / name, target / name)
            entries.append(
                {
                    "id": f"sample:{folder}",
                    "set": "sample",
                    "sample": folder,
                    "rules": rules_id,
                    "language": language,
                }
            )
    (to / "corpus.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries))
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry["set"]] = counts.get(entry["set"], 0) + 1
    return counts


def row_of(act_id: str, serialized, derived, issues) -> dict:
    from workbench.structure_check import issue_order

    kinds: dict[str, int] = {}
    for node in derived.nodes:
        kinds[node.kind] = kinds.get(node.kind, 0) + 1
    return {
        "id": act_id,
        "rules": derived.rules_id,
        "profile": serialized.profile_id,
        "text_sha256": serialized.content_hash,
        "structure_sha256": derived.structure_hash,
        "counts": dict(sorted(kinds.items())),
        "issues": sorted(([i.level, i.code, i.page, i.unit] for i in issues), key=issue_order),
    }


def build(folder: Path) -> Iterator[dict]:
    """Every text of a golden corpus, built from its fixed input."""
    from ingestion import calibrate

    for line in (folder / "corpus.jsonl").read_text().splitlines():
        entry = json.loads(line)
        try:
            if entry["set"] == "sample":
                pages, _ = calibrate.review_pages(folder / "samples" / entry["sample"])
                serialized = serialize.serialize(pages)
                derived = structure.derive(serialized, pages, entry["rules"], entry["language"])
                yield row_of(entry["id"], serialized, derived, serialized.issues + derived.issues)
                continue
            name = entry["id"].replace(":", "--")
            reading = json.loads((folder / "readings" / f"{name}.reading.json").read_text())
            reading = content.lay_out(entry["document"], reading)
            built = publication.build(entry["document"], content.final_pages(reading, {}), reading)
            yield row_of(entry["id"], built.serialized, built.structure, built.issues)
        except Exception as error:  # noqa: BLE001 - a text that cannot be built is a finding
            yield {"id": entry["id"], "failed": f"{type(error).__name__}: {error}"}
