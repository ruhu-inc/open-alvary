"""Who writes what (D4-06, QA-T6): the checks behind ``rights/ownership.json``.

The manifest names, for every fact kept in the public catalogue and the review database, the one module
that writes it, the tables it is kept in, the views worked out from it and any other module that touches
those tables, with why. Three things are compared with it, and each fails on its own:

- the code: every SQL or SQLAlchemy write names a table its module may write (``writes``);
- the imports: a module that writes a fact is imported only from where the manifest says, and no domain
  package imports a transport (``imports``);
- the plan of each database login (rights.logins) and, on a migrated database, what each login can in
  fact do, by grant, by inheritance and through functions that run as their owner (``effective``).

``python -m rights.ownership`` prints what is wrong, one line for each, and exits 1.
"""

import ast
import json
import re
import sys
from functools import cache
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path(__file__).with_suffix(".json")
PACKAGES = ("accounts", "api", "changes", "exports", "operations", "retrieval", "rights", "workbench")
# SQL here is written in capitals, so prose ("update the …") is never read as a write.
WRITE = re.compile(
    r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(?:ONLY\s+)?((?:\x00\d+\x00\.?)+[\w\"]*|[a-z_][\w.\"]*)"
)
VERBS = {"insert", "update", "delete"}
DML = ("INSERT", "UPDATE", "DELETE")


@cache
def manifest() -> dict:
    return json.loads(MANIFEST.read_text())


def tables(of: dict | None = None) -> dict[str, dict]:
    """Each table and the fact it belongs to. A table is of one fact."""
    found: dict[str, dict] = {}
    for fact in (of or manifest())["facts"]:
        for name in fact["tables"]:
            if name in found:
                raise ValueError(f"{name} belongs to two facts: {found[name]['fact']}; {fact['fact']}")
            found[name] = fact
    return found


def modules(root: Path = ROOT, packages=PACKAGES) -> dict[str, Path]:
    return {
        ".".join(path.relative_to(root).with_suffix("").parts): path
        for package in packages
        for path in sorted((root / package).rglob("*.py"))
        if "__pycache__" not in path.parts
    }


class _Writes(ast.NodeVisitor):
    """The tables one module writes: ``found`` by name, and ``unknown`` where the name is not readable."""

    def __init__(self, known: set[str]):
        self.known, self.found, self.unknown = known, set(), set()
        self.scopes: list[dict[str, set[str]]] = [{}]

    def _names(self, node) -> set[str]:
        """The tables an expression can stand for: the known names written in it, or what its variable
        was given in this function or module."""
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Table" and node.args:
            node = node.args[0]  # a table's definition: its name, not its columns
        said = {
            n.value.rsplit(".", 1)[-1]
            for n in ast.walk(node)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        } & self.known
        if said:
            return said
        for n in ast.walk(node):
            name = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else None
            if name is None:
                continue
            for scope in reversed(self.scopes):
                if name in scope:
                    return scope[name]
            if name in self.known:
                return {name}
        return set()

    def _scope(self, node):
        self.scopes.append({})
        for n in ast.walk(node):
            if isinstance(n, ast.Assign | ast.AnnAssign | ast.NamedExpr) and n.value is not None:
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                names, values = targets, [n.value]
                if len(targets) == 1 and isinstance(targets[0], ast.Tuple):
                    names = targets[0].elts
                    values = n.value.elts if isinstance(n.value, ast.Tuple) else [n.value] * len(names)
                    if len(values) != len(names):
                        continue
                else:
                    values = values * len(names)
                for target, value in zip(names, values, strict=True):
                    label = getattr(target, "id", getattr(target, "attr", None))
                    if label and (said := self._names(value)):
                        self.scopes[-1].setdefault(label, set()).update(said)
            elif isinstance(n, ast.For | ast.comprehension) and (said := self._names(n.iter)):
                for t in ast.walk(n.target):
                    if isinstance(t, ast.Name):
                        self.scopes[-1].setdefault(t.id, set()).update(said)

    def visit_Module(self, node):
        self._scope(node)
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        self._scope(node)
        self.generic_visit(node)
        self.scopes.pop()

    def _sql(self, words: str, parts: list):
        for match in WRITE.finditer(words):
            target = match[2]
            if match[1] == "UPDATE" and not re.search(r"\bSET\b", words[match.end() :]):
                continue  # FOR UPDATE, a grant's list, or prose
            name = target.replace('"', "").rsplit(".", 1)[-1]
            if "\x00" in name:
                expression = parts[int(re.findall(r"\x00(\d+)\x00", target)[-1])]
                said = self._names(expression)
                (self.found if said else self.unknown).update(said or {ast.unparse(expression)})
            else:
                (self.found if name in self.known else self.unknown).add(name)

    def visit_JoinedStr(self, node):
        words, parts = "", []
        for value in node.values:
            if isinstance(value, ast.FormattedValue):
                words += f"\x00{len(parts)}\x00"
                parts.append(value.value)
            else:
                words += str(value.value)
        self._sql(words, parts)
        self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, str):
            self._sql(node.value, [])

    def visit_Call(self, node):
        verb, target = None, None
        if isinstance(node.func, ast.Name) and node.func.id in VERBS and node.args:
            verb, target = node.func.id, node.args[0]
        elif (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in VERBS
            and not (node.args or node.keywords)
        ):
            verb, target = node.func.attr, node.func.value
        if verb and target is not None:
            said = self._names(target)
            if not said and isinstance(node.func, ast.Name):
                self.unknown.add(ast.unparse(target))
            self.found |= said
        self.generic_visit(node)


def writes(source: str, known: set[str]) -> tuple[set[str], set[str]]:
    reader = _Writes(known)
    reader.visit(ast.parse(source))
    return reader.found, reader.unknown


def imports(found: dict[str, Path]) -> dict[str, set[str]]:
    """Each module and the modules of this repository it imports, wherever in it the import stands."""
    graph = {}
    for name, path in found.items():
        said = set()
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                said |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                said |= {node.module} | {f"{node.module}.{a.name}" for a in node.names}
        graph[name] = said & found.keys()
    return graph


def code(found: dict[str, Path], of: dict | None = None) -> list[str]:
    """Writes no fact allows, and imports the boundaries refuse."""
    of = of or manifest()
    owner = tables(of)
    by_name: dict[str, list[dict]] = {}
    for full, fact in owner.items():
        by_name.setdefault(full.split(".", 1)[1], []).append(fact)
    problems = []
    for name, path in found.items():
        written, unknown = writes(path.read_text(), set(by_name))
        for expression in sorted(unknown):
            stated = of["unreadable"].get(name, {}).get(expression)
            if stated is None:
                problems.append(f"{name}: writes to {expression}, which the manifest does not place")
            else:
                written |= set(stated)
        for table in sorted(written):
            facts = by_name.get(table, [])
            if not any(name == fact["writer"] or name in fact["also"] for fact in facts):
                whose = "; ".join(f"{fact['fact']} ({fact['writer']})" for fact in facts) or "no fact"
                problems.append(f"{name}: writes {table}, which belongs to {whose}")
    graph, transports = imports(found), set(of["transports"])
    for fact in of["facts"]:
        for name in (fact["writer"], *fact["also"]):
            if name is not None and name not in found:
                problems.append(f"{fact['fact']}: {name} is not a module")
        for name in sorted(m for m, said in graph.items() if fact["writer"] in said):
            if name not in fact["importers"]:
                problems.append(f"{name}: imports {fact['writer']}, the writer of: {fact['fact']}")
    for name, said in graph.items():
        if name not in transports and name not in of["composition"]:
            problems += [f"{name}: domain code imports the interface {t}" for t in sorted(said & transports)]
    return problems


def _places(of: dict) -> dict[str, dict[str, set[str]]]:
    """login → table → what it may do, as the manifest says."""
    out: dict[str, dict[str, set[str]]] = {}
    for full, fact in tables(of).items():
        name = full.split(".", 1)[1]
        for login, may in fact["logins"].items():
            out.setdefault(login, {})[full] = set(may.get(name, ()))
    return out


def plan(of: dict | None = None) -> list[str]:
    """The login plans (rights.logins) against the manifest, both ways."""
    from rights.logins import LOGINS, NO_LOGIN

    of = of or manifest()
    owner, places, problems = tables(of), _places(of), []
    for role, login in LOGINS.items():
        short = role.removeprefix("open_alvary_")
        granted = {
            f"{kind}.{name}": may for kind, names in login.tables.items() for name, may in names.items()
        }
        if login.vectors:
            granted["changes.vectors_*"] = login.vectors
        for full in sorted(granted.keys() | places.get(short, {}).keys()):
            may = {verb for verb in DML if verb in granted.get(full, "")}
            if full not in owner:
                problems.append(f"{role}: is granted {full}, which belongs to no fact")
            elif may != places.get(short, {}).get(full, set()):
                problems.append(
                    f"{role}: may {', '.join(sorted(may)) or 'write nothing'} on {full}"
                    f" ({owner[full]['fact']}); the manifest says otherwise"
                )
        for signature in login.functions:
            if signature not in of["routines"]:
                problems.append(f"{role}: may call {signature}, which the manifest does not name")
    problems += [
        f"{kind}.{name}: belongs to no fact"
        for kind, names in NO_LOGIN.items()
        for name in sorted(names)
        if not any(full == f"{kind}.{name}" for full in owner) and name != "traffic_record_day_*"
    ]
    return problems


def effective(conn, namespace, of: dict | None = None) -> list[str]:
    """What each login can in fact do on a migrated database: by grant, on any one column, through a role
    it is a member of, and through the functions it may call that run as their owner."""
    from rights.logins import LOGINS

    of = of or manifest()
    owner, places, problems = tables(of), _places(of), []
    kinds = {namespace.base: "base"} | {
        namespace.schema(kind): kind for kind in ("corpus", "changes", "accounts")
    }

    def placed(schema: str, table: str) -> str:
        full = f"{kinds[schema]}.{table}"
        for part in ("vectors_", "traffic_record_day_"):
            if table.startswith(part):
                return f"{kinds[schema]}.{part}*" if part == "vectors_" else "accounts.traffic_record_day"
        return full

    held = conn.execute(
        text(
            "SELECT n.nspname AS schema, c.relname AS name, c.oid FROM pg_class c JOIN pg_namespace n"
            " ON n.oid = c.relnamespace WHERE n.nspname = ANY(:names) AND c.relkind IN ('r', 'p')"
        ),
        {"names": list(kinds)},
    ).all()
    problems += sorted(
        {
            f"{placed(r.schema, r.name)}: belongs to no fact"
            for r in held
            if placed(r.schema, r.name) not in owner
        }
    )
    for role in LOGINS:
        may = places.get(role.removeprefix("open_alvary_"), {})
        for row in held:
            full = placed(row.schema, row.name)
            can = (
                conn.execute(
                    text(
                        "SELECT has_any_column_privilege(:r, :t, 'INSERT') AS \"INSERT\","
                        " has_any_column_privilege(:r, :t, 'UPDATE') AS \"UPDATE\","
                        " has_table_privilege(:r, :t, 'DELETE') AS \"DELETE\""
                    ),
                    {"r": role, "t": row.oid},
                )
                .one()
                ._mapping
            )
            for verb in DML:
                if can[verb] and verb not in may.get(full, set()):
                    fact = owner.get(full, {}).get("fact", "no fact")
                    problems.append(f"{role}: can {verb} on {full} ({fact}), beyond the manifest")
        for signature, body in _as_owner(conn, namespace, role):
            touched = _written_in(body, {full.split(".", 1)[1] for full in owner})
            stated = set(of["routines"].get(signature, {}).get("writes", ()))
            if signature not in of["routines"]:
                problems.append(f"{role}: can call {signature}, which runs as its owner and is not named")
            elif touched - stated:
                problems.append(
                    f"{signature}: writes {', '.join(sorted(touched - stated))}, beyond the manifest"
                )
    return problems


def _as_owner(conn, namespace, role: str):
    names = {namespace.schema(kind): kind for kind in ("policy", "accounts", "changes", "corpus")}
    names[namespace.base] = "base"
    rows = conn.execute(
        text(
            "SELECT n.nspname AS schema, p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')' AS named,"
            " p.proname AS name, oidvectortypes(p.proargtypes) AS arguments, p.prosrc AS body"
            " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE p.prosecdef"
            " AND n.nspname = ANY(:names) AND has_function_privilege(:r, p.oid, 'EXECUTE') ORDER BY 1, 2"
        ),
        {"names": list(names), "r": role},
    )
    return [(f"{names[row.schema]}.{row.name}({row.arguments})", row.body) for row in rows]


def _written_in(body: str, known: set[str]) -> set[str]:
    said = re.findall(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(?:ONLY\s+)?([\w.\"]+)", body, re.I)
    return {name.replace('"', "").rsplit(".", 1)[-1] for name in said} & known


def main() -> int:
    problems = [*code(modules()), *plan()]
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print(f"Ownership manifest revision {manifest()['revision']}: {len(tables())} tables, no problem.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
