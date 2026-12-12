"""Which countries each ingestion stage may run for (docs/architecture/multi-country-ingestion-design.md).

    python -m ingestion.registry check ng prepare      # exit 0 if allowed, else 2 with the reason

Phase 0 holds only the allow-list: a country, and the stages built for it. A job asked to run a stage
for a country not listed here refuses before it touches the bucket, rather than falling through to
another country's code (before 2026-12-05 an unknown PREPARE_COUNTRY ran the Rwandan preparation).
Legal facts about a place (languages, gazettes, numbering) stay in schema/jurisdictions.json; this
file holds only what the pipeline may do. A country is added here when its stage is built and the
owner has approved it.

Stages:
    catalogue  read the sources' listings into the ledger (local, polite)
    fetch      the corpus-fetcher job: fetch an approved work list into sources/<country>/
    survey     the scan-reader job's survey: page counts and text layers, nothing billed (and the
               survey summary)
    read       the scan-reader job's billed readers: Layout Parser, OCR (and Rwanda's text-layer check),
               and writing their reading work list
    prepare    the corpus-preparer job: prepare, audit and details modes
"""

import sys

STAGES = ("catalogue", "fetch", "survey", "read", "prepare")

# Rwanda's Gazette was fetched from the operator's machine (ingestion.rwanda fetch). Owner, 2026-12-10,
# "Yes, fetch Rwanda here": its regulators' kept titles (ingestion.countries.rw) are fetched with the
# fetch job's own code run on the operator's machine (work/rw/fetch.json, FETCH_COUNTRY=rw). The cloud
# job's image predates this line, so it still refuses rw until the image is rebuilt.
COUNTRIES: dict[str, frozenset[str]] = {
    "rw": frozenset({"catalogue", "fetch", "read", "prepare"}),
    # Rwanda's scan-reader path has no survey (its text-layer check is "check", under read).
    "ng": frozenset({"catalogue", "fetch", "survey", "read", "prepare"}),
    # Owner, 2026-12-05: "continue with Ghana and South Africa": their wave 1 listings are catalogued
    # (ingestion.countries.gh, .za); 2026-12-06, "Yes, do both": their wave 1 files are fetched into the
    # private bucket; 2026-12-06, "Yes, run the survey": pages and text layers measured, nothing
    # billed; 2026-12-06, "Yes, approve the $819 budget": the Layout Parser and OCR on every page of
    # their wave 1 files (gh 17,342 pages, za 53,915). Preparation is not built for them.
    # 2026-12-06, "Yes, start Ghana's preparation after the switch": its PDFs into review collections
    # (ingestion.countries.gh.documents), into new folders only, as every preparation.
    "gh": frozenset({"catalogue", "fetch", "survey", "read", "prepare"}),
    # 2026-12-12, "Let's work on making these prepared in staging workbench": South Africa's, Uganda's and
    # OHADA's read files, Tanzania's banking regulators' and Rwanda's regulators' into review collections
    # (ingestion.countries.one_file), into new folders only.
    "za": frozenset({"catalogue", "fetch", "survey", "read", "prepare"}),
    # Owner, 2026-12-06: "Uganda's wave 1 ... We also need the OHADA": their wave 1 official sources
    # catalogued and fetched (surveys private-staging/ug-survey/, ohada-survey/). OHADA is the regional
    # business-law organisation (its Uniform Acts, Journal officiel and court), under its own code.
    # 2026-12-06, after their fetches: pages and text layers measured (the unbilled survey), so the owner
    # sees each reading's cost against the credit before any reading is billed.
    # 2026-12-06, "Yes, read all four": the Layout Parser and OCR on every surveyed page (Uganda 19,742
    # pages, about $227; OHADA 13,645, about $157), each work list capped at its surveyed pages.
    "ug": frozenset({"catalogue", "fetch", "survey", "read", "prepare"}),
    "ohada": frozenset({"catalogue", "fetch", "survey", "read", "prepare"}),
    # Owner, 2026-12-06: "We can fetch it but maybe not start Wave 1 and Wave 2 for OCR and Layout
    # parsed": Tanzania's wave 1 and wave 2 official sources catalogued and fetched (survey
    # private-staging/tz-survey/; ingestion.countries.tz). No survey, reading or preparation.
    # 2026-12-10, "Approve all six": the Layout Parser and OCR on Tanzania's kept banking and fintech
    # files only (bot, fiu: 47 files, 986 pages); its reading work list holds those files and no others,
    # so its wave 1 and wave 2 files stay unread until the owner releases them.
    "tz": frozenset({"catalogue", "fetch", "survey", "read", "prepare"}),
    # Rwanda's regulators (bnr, cma, fic; ingestion.countries.rw) are read as every other collection
    # (ingestion.cloud_read, work list work/rw/reading.json, readings under readings/rw/), not by the
    # Gazette's own reader: the scan-reader job takes SCAN_COUNTRY=rw-regulators for them. Owner,
    # 2026-12-10, "Approve all six": 67 files, 1,078 pages.
    "rw-regulators": frozenset({"read", "prepare"}),
}


def reader_stage(reader: str) -> str:
    """The stage a scan-reader run needs: "survey" for the unbilled survey, "read" for every reader."""
    return "survey" if reader == "survey" else "read"


class NotEnabled(SystemExit):
    """A stage asked for a country it is not built or approved for (exit status 2)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message
        self.code = 2

    def __str__(self) -> str:
        return self.message


def require(country: str | None, stage: str) -> str:
    """The country, checked: named, listed, and enabled for this stage. Raises NotEnabled otherwise."""
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    if not country:
        raise NotEnabled(f"no country named for {stage}: set it explicitly (one of {', '.join(COUNTRIES)})")
    if country not in COUNTRIES:
        raise NotEnabled(
            f"{country!r} is not an enabled country (enabled: {', '.join(COUNTRIES)}); "
            "add it to ingestion/registry.py when its pipeline is built and approved"
        )
    if stage not in COUNTRIES[country]:
        raise NotEnabled(
            f"{stage} is not enabled for {country} (enabled stages: {', '.join(sorted(COUNTRIES[country]))})"
        )
    return country


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 3 or args[0] != "check":
        print("usage: python -m ingestion.registry check <country> <stage>", file=sys.stderr)
        return 2
    try:
        require(args[1], args[2])
    except NotEnabled as refused:
        print(refused.message, file=sys.stderr)
        return 2
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
