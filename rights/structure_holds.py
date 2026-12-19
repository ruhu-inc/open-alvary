"""Local pilot. Deny structural assertions independently of the signed text.

A single protected file on the same POSIX volume is writable by review and
read-only to all readers. Never infer a replacement from a draft. No names,
document text, unpublished identifiers or new destinations are recorded.
"""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

SETTING = "ALVARY_STRUCTURE_HOLDS_FILE"
LIMIT = 1024 * 1024


def token(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def scope(work, language, content):
    return token(work, (language or "").strip() or "en", content)


def snapshot():
    """Empty when disabled. None on loss of a configured authority."""
    name = os.getenv(SETTING)
    if name is None:
        return frozenset()
    try:
        path = Path(name)
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as f:
            raw = f.read(LIMIT + 1)
        if len(raw) > LIMIT:
            return None
        rows = json.loads(raw.decode())
        if not isinstance(rows, list) or not all(
            isinstance(row, str) and re.fullmatch("[0-9a-f]{64}:[0-9a-f]{64}", row) for row in rows
        ):
            return None
        return frozenset(rows)
    except (OSError, ValueError, RecursionError):
        return None


def record(keys):
    """Deny before acknowledging the save. A rollback can leave a safe denial.

    Append-only union under a stable writer lock. Atomic replace keeps readers
    off intermediate states. Retrying a failed acknowledgement is harmless.
    """
    if not keys:
        return
    import fcntl

    path = Path(os.environ[SETTING])
    if snapshot() is None:
        raise ValueError("Unavailable structure holds")
    with path.with_name(path.name + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = snapshot()
        if old is None:
            raise ValueError("Unavailable structure holds")
        if keys <= old:
            return
        data = json.dumps(sorted(old | keys)).encode()
        if len(data) > LIMIT:
            raise ValueError("Structure hold limit reached")
        mode = path.stat().st_mode & 0o640
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            temp = Path(tmp.name)
            try:
                os.fchmod(tmp.fileno(), mode)
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
                os.replace(temp, path)
                fd = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            finally:
                temp.unlink(missing_ok=True)


def assertion(prefix, kind, locator, start, end, target=None):
    return prefix + ":" + token(kind, locator, start, end, target)


def pending(work, language, before, after):
    """Only explicit contradictions. A moved boundary alone never denies a section."""
    if before.text_sha256 != after.text_sha256:
        raise ValueError("Structure-only review requires unchanged text")
    prefix = scope(work, language, before.text_sha256)
    old = {n.locator: n for n in before.structure.nodes}
    new = {n.locator: n for n in after.structure.nodes}
    quotes = [n for n in new.values() if n.kind == "quotation"]
    keys = set()
    for node in old.values():
        if node.kind == "contents_entry" and node.target in old:
            replacement = new.get(node.locator)
            target = old[node.target]
            if replacement and replacement.target != node.target:
                keys.add(
                    assertion(
                        prefix,
                        node.kind,
                        node.locator,
                        node.start,
                        node.end,
                        (target.locator, target.start, target.end),
                    )
                )
        if (
            node.kind in ("section", "article")
            and node.locator not in new
            and any(q.start <= node.start < node.end <= q.end for q in quotes)
        ):
            keys.add(assertion(prefix, node.kind, node.locator, node.start, node.end))
    return keys


def applies(holds, version):
    if not holds:
        return holds is None
    prefix = scope(version.source_id, version.language, version.content_hash) + ":"
    return any(key.startswith(prefix) for key in holds)


def project(holds, versions, nodes):
    """Preserve the stored tree. Suppress a false section and its subtree or only the bad edge."""
    if not holds and holds is not None:
        return nodes
    if holds is None:
        return []
    prefixes = {v.id: scope(v.source_id, v.language, v.content_hash) for v in versions if applies(holds, v)}
    if not prefixes:
        return nodes
    by_id = {n.id: n for n in nodes}
    denied, unlink = set(), set()
    children = {}
    for n in nodes:
        if n.version_id not in prefixes:
            continue
        children.setdefault(n.parent_id, []).append(n.id)
        key = (prefixes[n.version_id], n.kind, n.locator, n.start_byte, n.end_byte)
        if n.kind in ("section", "article") and assertion(*key) in holds:
            denied.add(n.id)
        if n.kind == "contents_entry" and (target := by_id.get(n.target_node_id)):
            if assertion(*key, (target.locator, target.start_byte, target.end_byte)) in holds:
                unlink.add(n.id)
    todo = list(denied)
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in denied:
                denied.add(child)
                todo.append(child)
    return [
        n.model_copy(update={"target_node_id": None}) if n.id in unlink or n.target_node_id in denied else n
        for n in nodes
        if n.id not in denied
    ]
