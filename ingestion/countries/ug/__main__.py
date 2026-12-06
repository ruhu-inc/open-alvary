import sys

from ingestion import catalogue_engine
from ingestion.countries.ug import COUNTRY

sys.exit(catalogue_engine.main(COUNTRY))
