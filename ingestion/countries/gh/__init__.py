"""Ghana on the shared catalogue engine (ingestion.catalogue_engine): its approved wave 1 sources, a
listing reader for each, and the country the engine runs.

    python -m ingestion.countries.gh catalogue all --force   # every source's listing (no downloads)
    python -m ingestion.countries.gh reparse all             # the kept answers read again, no network
    python -m ingestion.countries.gh status

The owner approved cataloguing wave 1 on 2026-12-05 (the survey in private-staging/gh-survey/):
listings only. Fetching files and billed reading wait for a separate approval, and the registry
enables gh for "catalogue" alone. The sources are in .sources, the readers in .readers."""

import os
from pathlib import Path

from ingestion import catalogue_engine

from .readers import READERS
from .sources import HTML_SOURCES, SOURCES, TYPES

COUNTRY = catalogue_engine.Country(
    code="gh",
    staging=Path(os.environ.get("ALVARY_GH_STAGING", "private-staging/gh")),
    sources=SOURCES,
    readers=READERS,
    types=TYPES,
    html_sources=HTML_SOURCES,
    # The owner's review of the banking and fintech titles (2026-12-10): drops and unsure titles are
    # never fetched; the kept titles are.
    left_out=(Path(__file__).resolve().parents[2] / "catalogue" / "gh-left-out-2026-12-10.csv",),
)

__all__ = ["COUNTRY", "READERS", "SOURCES", "TYPES"]
