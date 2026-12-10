"""Uganda on the shared catalogue engine (ingestion.catalogue_engine): its approved wave 1 sources, a
listing reader for each, and the country the engine runs.

    python -m ingestion.countries.ug catalogue all --force   # every source's listing (no downloads)
    python -m ingestion.countries.ug reparse all             # the kept answers read again, no network
    python -m ingestion.countries.ug status

The owner approved cataloguing and fetching wave 1 on 2026-12-06 (the survey in
private-staging/ug-survey/); the registry enables ug for "catalogue" and "fetch". The catalogue reads
listings only: the cloud fetch job downloads from the ledger later. The sources are in .sources, the
readers in .readers."""

import os
from pathlib import Path

from ingestion import catalogue_engine

from .readers import READERS
from .sources import SOURCES, TYPES

COUNTRY = catalogue_engine.Country(
    code="ug",
    staging=Path(os.environ.get("ALVARY_UG_STAGING", "private-staging/ug")),
    sources=SOURCES,
    readers=READERS,
    types=TYPES,
    # The owner's review of the banking and fintech titles (2026-12-10): drops and unsure titles are
    # never fetched; the kept titles are.
    left_out=(Path(__file__).resolve().parents[2] / "catalogue" / "ug-left-out-2026-12-10.csv",),
)

__all__ = ["COUNTRY", "READERS", "SOURCES", "TYPES"]
