"""The developer documentation's API reference data: REST v1's OpenAPI document, the MCP tools and the
plans, copied from the code into web/src/docs/data so the reference pages are built from what the API
actually serves. Run after changing a route, a response model or a tool; the tests fail until the
copies match.

    python -m scripts.docs_reference          write the copies
    python -m scripts.docs_reference --check  exit 1 if they differ
    python -m scripts.docs_reference --release  also reject an undated correction
"""

import json
import re
import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import create_engine

from accounts.store import listed_plans
from api import support
from api.emission import MAX_SINGLE_RESPONSE_BYTES
from api.mcp import MAX_ENVELOPE_BYTES, MAX_TOOL_BYTES, SUPPORTED_PROTOCOL_VERSIONS, TOOLS
from api.store import ROOT, Store
from api.v1 import create_v1_app

DATA = ROOT / "web" / "src" / "docs" / "data"
INVENTORY = "../../../../api/inventory.json"
# REST promises no deadline of its own, so none is stated.
UNITS = {
    "rest": {"deadline_seconds": None, "largest_answer_bytes": MAX_SINGLE_RESPONSE_BYTES},
    "mcp": {
        "deadline_seconds": 10,
        "largest_answer_bytes": MAX_TOOL_BYTES,
        "largest_message_bytes": MAX_ENVELOPE_BYTES,
    },
}


def documents() -> dict[str, str]:
    # The document is generated from the routes alone: the engine is never connected (PostgreSQL,
    # so the change routes are included as in production).
    engine = create_engine("postgresql+psycopg://reference@127.0.0.1:1/none")
    with tempfile.TemporaryDirectory() as releases:
        spec = create_v1_app(Store(engine), Path(releases), lambda: []).openapi()
    engine.dispose()
    return {
        "openapi.json": json.dumps(spec, indent=2, ensure_ascii=False) + "\n",
        "mcp-tools.json": json.dumps(TOOLS, indent=2, ensure_ascii=False) + "\n",
        # The plans the console lists (published, with a listing action), as /tiers answers them.
        "plans.json": json.dumps(listed_plans(), indent=2, ensure_ascii=False) + "\n",
        # How far each operation is supported, as a reader is shown it, and the whole for whoever runs it.
        "support.json": json.dumps(support.shown(), indent=2, ensure_ascii=False) + "\n",
        INVENTORY: json.dumps(
            support.inventory(spec, TOOLS, UNITS, SUPPORTED_PROTOCOL_VERSIONS), indent=1, ensure_ascii=False
        )
        + "\n",
    }


def correction_dated(page: str) -> bool:
    """Check the correction's heading and its reference in the original entry."""
    if "DATE TO BE SET AT RELEASE" in page:
        return False
    entries = re.split(r"^## ", page, flags=re.M)[1:]
    corrections = [entry for entry in entries if "Correction to the entry of 7 December 2026" in entry]
    original = [entry for entry in entries if entry.startswith("7 December 2026\n")]
    if len(corrections) != 1 or len(original) != 1:
        return False
    heading = corrections[0].splitlines()[0]
    if re.findall(r"\(Corrected on ([^:\n]+): this sentence was wrong\.", original[0]) != [heading]:
        return False
    match = re.fullmatch(r"([1-9]\d?) ([A-Za-z]+) (\d{4})", heading)
    if not match:
        return False
    months = "January February March April May June July August September October November December".split()
    try:
        correction = date(int(match[3]), months.index(match[2]) + 1, int(match[1]))
        return date(2026, 12, 7) < correction <= datetime.now(UTC).date()
    except ValueError:
        return False


def main(argv: list[str]) -> int:
    stale = [
        name
        for name, text in documents().items()
        if not (DATA / name).is_file() or (DATA / name).read_text() != text
    ]
    if "--release" in argv and not correction_dated((DATA.parent / "content/changelog.md").read_text()):
        print(
            "Set the same valid release date (no later than today UTC) in the correction heading and the 7 December entry."
        )
        return 1
    if "--check" in argv or "--release" in argv:
        for name in stale:
            print(f"web/src/docs/data/{name} is out of date: run python -m scripts.docs_reference")
        return 1 if stale else 0
    DATA.mkdir(parents=True, exist_ok=True)
    for name, text in documents().items():
        (DATA / name).write_text(text)
    print("Wrote", ", ".join(sorted(documents())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
