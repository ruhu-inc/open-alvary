"""The workbench's page scripts are classic scripts in one scope: a name declared at the top of two of
them stops the page from loading, and a script the page does not load does nothing. Neither sets a
style attribute, which the page's content security policy would block."""

import re
from itertools import combinations
from pathlib import Path

from workbench import content

STATIC = Path(content.__file__).parent / "static"
DECLARED = re.compile(r"^(?:const|let|var|function|async function) ([A-Za-z_$][\w$]*)", re.M)
LOADED = re.findall(r'<script src="/static/([\w.-]+)"', (STATIC / "index.html").read_text())


def test_every_script_is_loaded_and_no_two_share_a_top_level_name():
    assert sorted(LOADED) == sorted(p.name for p in STATIC.glob("*.js"))
    names = {name: set(DECLARED.findall((STATIC / name).read_text())) for name in LOADED}
    for one, other in combinations(LOADED, 2):
        assert not names[one] & names[other], (one, other)


def test_the_scripts_written_for_a_strict_policy_set_no_style_attribute():
    for name in (
        "structure.js",
        "structure-review.js",
        "dated.js",
        "series.js",
        "identity.js",
        "lapsed.js",
        "law-links.js",
    ):
        assert not re.search(r"\bstyle\s*:\s*[\"'`]", (STATIC / name).read_text()), name
