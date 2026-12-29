"""Every problem the text's structure can raise has plain words on the document's page, never its code."""

import ast
import re
from pathlib import Path

WORKBENCH = Path(__file__).parent.parent / "workbench"


def raised() -> set[str]:
    codes = set()
    for name in (
        "structure",
        "structure_changes",
        "structure_inventory",
        "publication",
        "serialize",
        "source_regions",
    ):
        for node in ast.walk(ast.parse((WORKBENCH / f"{name}.py").read_text())):
            if (
                not isinstance(node, ast.Call)
                or len(node.args) < 2
                or not isinstance(node.args[0], ast.Constant)
            ):
                continue
            called = getattr(node.func, "attr", getattr(node.func, "id", ""))
            code = node.args[1]
            if called in ("issue", "Issue") and node.args[0].value in ("error", "warning"):
                if isinstance(code, ast.Constant):
                    codes.add(code.value)
    return codes


def test_every_problem_has_plain_words():
    script = (WORKBENCH / "static" / "app.js").read_text()
    names = script.split("const ISSUES = {", 1)[1].split("};", 1)[0]
    codes = raised()
    assert {"sections_missing", "running_head"} <= codes  # the reader above still finds them
    assert codes - set(re.findall(r"^  (\w+):", names, re.M)) == set()
