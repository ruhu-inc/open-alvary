import sys

from ingestion import catalogue_engine
from ingestion.countries.rw import COUNTRY

sys.exit(catalogue_engine.main(COUNTRY))
