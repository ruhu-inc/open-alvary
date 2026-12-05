import sys

from ingestion import catalogue_engine
from ingestion.countries.za import COUNTRY

sys.exit(catalogue_engine.main(COUNTRY))
