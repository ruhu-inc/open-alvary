"""The two faults of a machine reading found from the words alone (workbench.page_hints). The page editor's
copy of the rules answers the same examples in workbench/editor/test/editor.test.js."""

import json
from pathlib import Path

import pytest

from workbench.page_hints import describes_picture, joined_items

EXAMPLES = json.loads((Path(__file__).parent / "fixtures" / "page_hints.json").read_text())


@pytest.mark.parametrize(("line", "wanted"), EXAMPLES["joined"])
def test_a_joined_list_is_found_and_a_sentence_is_not(line, wanted):
    starts = joined_items(line)
    assert len(starts) == len(wanted)
    assert all(line[at:].startswith(words) for at, words in zip(starts, wanted, strict=True))


@pytest.mark.parametrize(("words", "wanted"), EXAMPLES["picture"])
def test_the_readers_words_about_a_picture_are_told_from_the_laws(words, wanted):
    assert describes_picture(words) is wanted
