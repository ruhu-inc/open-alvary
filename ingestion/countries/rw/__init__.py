"""Rwanda's regulators on the shared catalogue engine (ingestion.catalogue_engine), beside the Official
Gazette and the Law Reform Commission's laws, which ingestion.rwanda catalogues with its own directory
crawler and ledger. The two are kept apart: these sources have their own staging folder
(private-staging/rw-regulators) and ledger, mirrored to state/rw-regulators/ in the bucket, so neither
reads or overwrites entries it does not know. Their files go under sources/rw/<source>/ with Rwanda's.

    python -m ingestion.countries.rw catalogue all --force   # every source's listing (no downloads)
    python -m ingestion.countries.rw reparse all             # the kept answers read again, no network
    python -m ingestion.countries.rw status

Owner, 2026-12-08: "add CBN to the list of sources and including Central Banks from other countries":
the National Bank of Rwanda first. The registry enables rw for "catalogue" only here: fetching from
these sources waits for the owner, as Rwanda's fetch was never moved to the cloud job."""

import os
from pathlib import Path

from ingestion import catalogue_engine

from .readers import READERS
from .sources import SOURCES, TYPES

COUNTRY = catalogue_engine.Country(
    code="rw",
    staging=Path(os.environ.get("ALVARY_RW_REGULATORS_STAGING", "private-staging/rw-regulators")),
    sources=SOURCES,
    readers=READERS,
    types=TYPES,
    state="rw-regulators",  # state/rw/ is ingestion.rwanda's: its ledger must never be overwritten
    # The owner's review of the banking and fintech titles (2026-12-10): drops and unsure titles are
    # never fetched; the kept titles are.
    left_out=(Path(__file__).resolve().parents[2] / "catalogue" / "rw-left-out-2026-12-10.csv",),
)

__all__ = ["COUNTRY", "READERS", "SOURCES", "TYPES"]
