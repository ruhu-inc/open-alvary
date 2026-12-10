"""Tanzania on the shared catalogue engine (ingestion.catalogue_engine): its approved wave 1 and wave 2
sources, a listing reader for each, and the country the engine runs.

    python -m ingestion.countries.tz catalogue all --force   # every source's listing (no downloads)
    python -m ingestion.countries.tz reparse all             # the kept answers read again, no network
    python -m ingestion.countries.tz status

The owner approved cataloguing and fetching waves 1 and 2 on 2026-12-06 (the survey in
private-staging/tz-survey/), not reading them: the registry enables tz for "catalogue" and "fetch" only.
The catalogue reads listings only: the cloud fetch job downloads from the ledger later. The sources are
in .sources, the readers in .readers."""

import os
from pathlib import Path

from ingestion import catalogue_engine

from .readers import READERS
from .sources import SOURCES, TYPES

COUNTRY = catalogue_engine.Country(
    code="tz",
    staging=Path(os.environ.get("ALVARY_TZ_STAGING", "private-staging/tz")),
    sources=SOURCES,
    readers=READERS,
    types=TYPES,
    # The owner's review of the banking and fintech titles (2026-12-10): drops and unsure titles are
    # never fetched; the kept titles are.
    left_out=(Path(__file__).resolve().parents[2] / "catalogue" / "tz-left-out-2026-12-10.csv",),
)

__all__ = ["COUNTRY", "READERS", "SOURCES", "TYPES"]
