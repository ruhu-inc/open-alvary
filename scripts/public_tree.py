"""Refuse design documents and the legal corpus in this public repository.

    python scripts/public_tree.py tree HEAD            # the files of one commit (CI)
    python scripts/public_tree.py push <commit>...     # every file of every commit no remote has yet

Design documents and the texts of the law are kept outside git: the corpus is read on the website and
through the API and MCP. `push` reads the whole history being sent, since a file a later commit removes
is public all the same. The maintainers' pre-push hook runs it; only the standard library is used.
"""

import re
import subprocess
import sys
from pathlib import PurePosixPath

# Planning tools that go with the design documents.
DESIGN_FILES = {
    "scripts/planning_contracts.py",
    "scripts/spec_models.py",
    "scripts/verify_spec.py",
    "tests/test_planning_execution.py",
    "tests/test_spec_contracts.py",
}
DESIGN_FOLDERS = ("docs/", ".claude/", ".agents/")
# Prose lives in the website's own guides and in files named for what a repository needs.
PROSE = {".md", ".mdx", ".rst"}
PROSE_FOLDERS = ("web/src/docs/content/", ".github/")
PROSE_NAMES = {"README.md", "CONTRIBUTING.md", "SECURITY.md", "DATA-LICENSE.md", "THIRD_PARTY_NOTICES.md"}

CORPUS_FOLDERS = re.compile(r"(^|/)(private-staging|artifacts|backups|collections[^/]*|readings|corpus)/")
# The metadata pilot of 2026-10-05: catalogue entries and links, its text files empty.
CORPUS_ALLOWED = "releases/2026-10-05/ng/corpus/"
CORPUS_NAMES = re.compile(r"(\.reading\.json|(^|/)(ocr|layout)\.json)$")
DOCUMENTS = set(
    ".pdf .doc .docx .odt .rtf .xls .xlsx .ods .ppt .pptx .epub .djvu .tif .tiff .jp2 "
    ".zip .tar .gz .tgz .bz2 .xz .7z .rar .parquet .arrow .db .sqlite .sqlite3 .dump".split()
)
DATA = {".json", ".jsonl", ".ndjson", ".txt", ".csv", ".tsv", ".xml", ".html"}
# A machine reading of a page gives each word its place. A test may hold one only with invented words.
PLACED_WORD = re.compile(rb'"(?:xmin|boundingPoly|bounding_box|layout_confidence)"')
INVENTED = b"Invented words"


def refusal(path: str) -> str | None:
    """Why a path may not be in the repository, from its name alone."""
    suffix = PurePosixPath(path).suffix.lower()
    if path in DESIGN_FILES or path.startswith(DESIGN_FOLDERS):
        return "design document"
    if suffix in PROSE and PurePosixPath(path).name not in PROSE_NAMES and not path.startswith(PROSE_FOLDERS):
        return "prose outside the published guides (a design document?)"
    if path.startswith(CORPUS_ALLOWED):
        return None
    if CORPUS_FOLDERS.search(path) or CORPUS_NAMES.search(path):
        return "legal corpus"
    if suffix in DOCUMENTS:
        return "document, archive or database"
    return None


def _git(*args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], input=stdin, stdout=subprocess.PIPE, check=True).stdout


def _tree(commit: str) -> set[tuple[str, str]]:
    found = set()
    for entry in _git("ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            kind, oid = meta.split()[1:3]
            if kind == b"blob":
                found.add((oid.decode(), path.decode("utf-8", "replace")))
    return found


def files(mode: str, commits: list[str]) -> set[tuple[str, str]]:
    """(blob, path) of one commit, or of each file any commit not yet on a remote adds or changes."""
    if mode == "tree":
        return set().union(*(_tree(commit) for commit in commits))
    found: set[tuple[str, str]] = set()
    for commit in _git("rev-list", *commits, "--not", "--remotes").decode().split():
        # -m: a merge is compared with each parent; --root: a first commit adds all it holds.
        raw = _git("diff-tree", "-r", "-m", "--root", "--no-commit-id", "--no-renames", "-z", commit)
        fields = raw.split(b"\0")
        for meta, path in zip(fields[::2], fields[1::2], strict=False):
            oid = meta.split()[3].decode()
            if meta.split()[1] != b"160000" and oid.strip("0"):
                found.add((oid, path.decode("utf-8", "replace")))
    return found


def check(mode: str, commits: list[str]) -> dict[str, str]:
    """Each refused path and why."""
    refused: dict[str, str] = {}
    for oid, path in files(mode, commits):
        reason = refusal(path)
        if reason is None and PurePosixPath(path).suffix.lower() in DATA:
            body = _git("cat-file", "blob", oid)
            if len(PLACED_WORD.findall(body)) >= 50 and INVENTED not in body:
                reason = f"machine reading of a page, not marked as invented words ({oid[:10]})"
        if reason:
            refused[path] = reason
    return refused


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("tree", "push"):
        print(__doc__, file=sys.stderr)
        return 2
    refused = check(argv[0], argv[1:])
    if not refused:
        return 0
    print("Design documents and the legal corpus are never published on GitHub:", file=sys.stderr)
    for path, reason in sorted(refused.items())[:40]:
        print(f"  {path}: {reason}", file=sys.stderr)
    if len(refused) > 40:
        print(f"  … and {len(refused) - 40} more", file=sys.stderr)
    if argv[0] == "push":
        print("A file removed by a later commit is still in the history being sent.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
