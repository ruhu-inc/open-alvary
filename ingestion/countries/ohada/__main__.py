import sys

from ingestion import catalogue_engine
from ingestion.countries.ohada import COUNTRY

sys.exit(catalogue_engine.main(COUNTRY))
