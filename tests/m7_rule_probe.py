"""Run two publishing runs in a fresh interpreter and print the repository files it loaded (one per line).

Used by test_m7_bounded_findings: a test process has loaded what other tests needed too. Not a test.
"""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402
from test_publish import EVIDENCE, TEXT_DECISION, Collection, named_judgment  # noqa: E402

from api.store import Store, metadata  # noqa: E402
from operations import publish  # noqa: E402

with tempfile.TemporaryDirectory() as folder:
    here = Path(folder)
    publish.DECISIONS = here
    publish.decide("rw", "Ada Reviewer", 12, [], "", "")
    publish.decide_text("rw", "Ada Reviewer", 12, EVIDENCE, **TEXT_DECISION)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    metadata.create_all(engine)
    collection = Collection(here)
    collection.add("rw-law", "rw-law")
    collection.add("rw-annex", "rw-law", words="An annex.", raw="8" * 64, role="annex")
    collection.add("rw-case", "rw-case", words="A judgment.", raw="c" * 64, record=named_judgment())
    collection.run(Store(engine))
    collection.approve("rw-law", "Changed.")
    collection.run(Store(engine))
    collection.run(Store(engine), full=True)

for module in list(sys.modules.values()):
    path = Path(getattr(module, "__file__", None) or "/").resolve()
    if path.is_relative_to(ROOT) and not path.is_relative_to(ROOT / "tests"):
        print(path.relative_to(ROOT).as_posix())
