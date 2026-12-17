"""Design documents and the legal corpus never reach the public repository (scripts/public_tree.py)."""

import json
import subprocess

import pytest

from scripts import public_tree


@pytest.mark.parametrize(
    "path",
    [
        "docs/specification/data-contract.md",
        "docs/architecture/plan.md",
        "scripts/verify_spec.py",
        ".claude/skills/workbench-review/SKILL.md",
        "ingestion/structure-rules-plan.md",
        "private-staging/ng/act.reading.json",
        "tests/fixtures/ng/act.reading.json",
        "tests/fixtures/ng/ocr.json",
        "collections-2026-12-13-ng-ocr/manifest.json",
        "releases/2027-01-01/ng/corpus/versions.jsonl",
        "tests/fixtures/ng/act.PDF",
        "backups/review.dump",
    ],
)
def test_design_documents_and_corpus_files_are_refused(path):
    assert public_tree.refusal(path)


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "ingestion/courts/README.md",
        "web/src/docs/content/console.md",
        "web/public/guide/plans.webp",
        "releases/2026-10-05/ng/corpus/sources.jsonl",
        "schema/corpus.schema.json",
        "scripts/docs_reference.py",
    ],
)
def test_the_repository_s_own_files_are_not_refused(path):
    assert public_tree.refusal(path) is None


@pytest.fixture
def repository(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{name}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{name}_EMAIL", "test@example.org")

    def git(*args):
        return subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(**changes):
        for name, body in changes.items():
            path = tmp_path / name.replace("__", "/")
            if body is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body)
        git("add", "-A")
        git("commit", "-q", "--allow-empty", "-m", "change")
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    commit(README="start")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    return git, commit


def test_a_file_a_later_commit_removed_is_still_refused_on_push(repository):
    git, commit = repository
    commit(docs__plan="the design")
    commit(docs__plan=None)
    assert public_tree.check("tree", ["HEAD"]) == {}
    assert public_tree.check("push", ["HEAD"]) == {"docs/plan": "design document"}
    assert public_tree.main(["push", "HEAD"]) == 1


def test_what_a_merge_brings_in_is_read_and_what_a_remote_has_is_not(repository):
    git, commit = repository
    git("checkout", "-q", "-b", "side")
    commit(docs__side="the design")
    git("checkout", "-q", "main")
    commit(code="x = 1")
    git("merge", "-q", "--no-ff", "-m", "merge", "side")
    assert list(public_tree.check("push", ["main"])) == ["docs/side"]
    git("update-ref", "refs/remotes/origin/main", "main")
    assert public_tree.main(["push", "main"]) == 0


def test_a_page_s_machine_reading_is_refused_unless_its_words_are_invented(repository):
    _, commit = repository
    words = [{"xmin": k, "text": "word"} for k in range(60)]
    (real, invented) = ({"source": source, "words": words} for source in ("Act 1", "Invented words"))
    with open("real.json", "w") as a, open("invented.json", "w") as b:
        json.dump(real, a)
        json.dump(invented, b)
    commit()
    assert list(public_tree.check("push", ["HEAD"])) == ["real.json"]


def test_this_repository_s_files_pass():
    """As the files are now, committed or staged; a checkout without git has nothing to push."""
    listed = subprocess.run(["git", "ls-files"], capture_output=True, text=True)
    if listed.returncode:
        pytest.skip("not a git checkout")
    assert {path: why for path in listed.stdout.splitlines() if (why := public_tree.refusal(path))} == {}
