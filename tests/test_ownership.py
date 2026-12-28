"""D4-06 and QA-T6: the ownership manifest against the code, the imports and the login plans. Each fault
is planted alone and named with its fact and module; without it the check is clean."""

import copy

import pytest

from rights import logins, ownership


@pytest.fixture(scope="module")
def found():
    return ownership.modules()


@pytest.fixture
def planted(found, tmp_path):
    """The repository's modules, with one of them changed or one added."""

    def plant(name, source, *, instead=False):
        before = found[name].read_text() if name in found and not instead else ""
        path = tmp_path / (name + ".py")
        path.write_text(before + "\n" + source + "\n")
        return found | {name: path}

    return plant


def test_the_repository_agrees_with_its_manifest(found):
    assert ownership.code(found) == [] and ownership.plan() == []
    for fact in ownership.manifest()["facts"]:
        assert fact["fact"] and all(why.strip() for why in fact["also"].values()), fact


@pytest.mark.parametrize(
    "sql",
    [
        "conn.execute(\"INSERT INTO corpus.treatment_assertion (body) VALUES ('x')\")",
        "conn.execute(f\"UPDATE {t['treatment_assertion']} SET body = 'x'\")",
        "table = ns.qualified(conn, 'corpus', 'treatment_assertion')\nconn.execute(f'DELETE FROM {table}')",
        "conn.execute(insert(treatment_assertion).values(body='x'))",
        "conn.execute(treatment_assertion.insert(), rows)",
    ],
)
def test_a_second_writer_of_treatments_is_named(planted, sql):
    [problem] = ownership.code(planted("changes.second", sql))
    assert problem == (
        "changes.second: writes treatment_assertion, which belongs to How one opinion treats a proposition"
        " (operations.treatments)"
    )


def test_a_write_the_reader_cannot_place_is_refused_not_passed_over(planted):
    [problem] = ownership.code(planted("operations.other", "conn.execute(f'DELETE FROM {somewhere}')"))
    assert problem == "operations.other: writes to somewhere, which the manifest does not place"
    [problem] = ownership.code(
        planted("operations.other", "conn.execute('INSERT INTO new_table (a) VALUES (1)')")
    )
    assert "new_table" in problem
    prose = '"""Update the table, then delete from it. SELECT 1 FROM a FOR UPDATE."""'
    assert ownership.code(planted("operations.other", prose)) == []


@pytest.mark.parametrize(
    "module,line,problem",
    [
        ("api.mcp", "from operations.treatments import stage",
         "api.mcp: imports operations.treatments, the writer of: How one opinion treats a proposition"),
        ("retrieval.verify", "from api import mcp", "retrieval.verify: domain code imports the interface api.mcp"),
        ("operations.precedent", "def late():\n    import api.site",
         "operations.precedent: domain code imports the interface api.site"),
    ],
)  # fmt: skip
def test_an_import_across_a_boundary_is_named(planted, module, line, problem):
    assert problem in ownership.code(planted(module, line))


def test_a_login_plan_beyond_the_manifest_or_a_table_of_no_fact_is_named(monkeypatch):
    plan = copy.deepcopy(logins.CATALOGUE.tables)
    plan["corpus"]["treatment_assertion"] = "SELECT, INSERT"
    plan["corpus"]["something_new"] = "SELECT"
    wider = logins.Login(logins.CATALOGUE.role, plan, (*logins.CATALOGUE.functions, "policy.something()"))
    monkeypatch.setitem(logins.LOGINS, logins.CATALOGUE.role, wider)
    assert ownership.plan() == [
        "open_alvary_catalogue: is granted corpus.something_new, which belongs to no fact",
        "open_alvary_catalogue: may INSERT on corpus.treatment_assertion (How one opinion treats a"
        " proposition); the manifest says otherwise",
        "open_alvary_catalogue: may call policy.something(), which the manifest does not name",
    ]


def test_a_table_of_two_facts_is_refused():
    twice = copy.deepcopy(ownership.manifest())
    twice["facts"].append(twice["facts"][0] | {"fact": "Again"})
    with pytest.raises(ValueError, match="belongs to two facts"):
        ownership.tables(twice)
