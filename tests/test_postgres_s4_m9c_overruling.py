"""S4 (M9c safety fix): an overruling is the court's.

A treatment recorded from a dissent, a concurrence or an opinion not identified could be recorded as
``overrules``. It was then listed under "Overruled by" on the earlier judgment and announced on it as
overruled. What a dissent says of a judgment is not an overruling. The writer now refuses such a record,
and one already stored is neither served nor announced.
"""

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from test_citations import CITED, CITING, case_law
from test_postgres import pg_engine as pg_engine  # noqa: F401
from test_postgres_citations import overruling, publish, related, to_act, to_judgment, treatment_events
from test_postgres_citations import store as store  # noqa: F401
from test_postgres_citations import v1 as v1  # noqa: F401

from changes.record import namespace
from operations import citations

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("opinion", ["dissent", "concurrence", "plurality", "order", "unknown"])
def test_the_writer_refuses_an_overruling_from_any_opinion_but_the_majority(store, opinion):
    case_law(store)
    with pytest.raises((ValidationError, citations.Refused), match="majority"):
        publish(store, to_judgment(overruling(opinion=opinion)))
    # Another finding from a dissent is recorded as before, and says whose it is.
    assert publish(store, to_judgment(overruling(kind="doubts", opinion=opinion)))["citations_added"] == 1


def test_an_overruling_already_stored_from_a_dissent_is_neither_served_nor_announced(store, v1):
    case_law(store)
    publish(store, to_judgment(overruling()))
    assert [i["kind"] for i in related(v1, CITED)["items"]] == ["overruled_by", "cited_by"]
    assert len(treatment_events(store)) == 2
    with store.engine.begin() as conn:  # a row from before the rule: the opinion was a dissent
        table = namespace(conn).qualified(conn, "corpus", "judicial_treatment")
        conn.execute(text(f"UPDATE {table} SET opinion = 'dissent'"))
    assert [i["kind"] for i in related(v1, CITED)["items"]] == ["cited_by"]  # the citation stays
    assert "overrules" not in [i["kind"] for i in related(v1, CITING)["items"]]
    assert related(v1, CITED, kind="overruled_by")["total"] == 0
    # The next recording corrects what was announced: both events withdrawn, none added.
    publish(store, to_act())  # any later recording that concerns the judgment
    events = treatment_events(store)
    assert len(events) == 4, events
    for event in events[2:]:
        assert event["event_revision"] == 2 and event["change_reason"] == "corrected"
        assert event["payload"]["treatment"]["review_state"] == "withdrawn"
