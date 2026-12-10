"""OHADA, with the regional business-law bodies its member states share (BCEAO, CIMA, OAPI, UEMOA), on
the shared catalogue engine (ingestion.catalogue_engine): their approved wave 1 sources, a listing reader
for each, and the "country" the engine runs (code "ohada", the regional layer Côte d'Ivoire and Senegal
share).

    python -m ingestion.countries.ohada catalogue bceao --force   # one source's listing (no downloads)
    python -m ingestion.countries.ohada reparse all              # the kept answers read again, no network
    python -m ingestion.countries.ohada status

The owner approved cataloguing and fetching wave 1 on 2026-12-06 (the survey in
private-staging/ohada-survey/); the registry enables "ohada" for both. The sources are in .sources, the
readers in .readers."""

import os
from pathlib import Path

from ingestion import catalogue_engine

from .readers import READERS
from .sources import HTML_SOURCES, SOURCES, TYPES

COUNTRY = catalogue_engine.Country(
    code="ohada",
    staging=Path(os.environ.get("ALVARY_OHADA_STAGING", "private-staging/ohada")),
    sources=SOURCES,
    readers=READERS,
    types=TYPES,
    html_sources=HTML_SOURCES,
    # The owner's review of the banking and fintech titles (2026-12-10): drops and unsure titles are
    # never fetched; the kept titles are.
    left_out=(Path(__file__).resolve().parents[2] / "catalogue" / "ohada-left-out-2026-12-10.csv",),
)

__all__ = ["COUNTRY", "READERS", "SOURCES", "TYPES"]
