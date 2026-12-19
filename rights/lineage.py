"""Additional restrictions on public derivation links. No grant of access to either text."""

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Restrictions:
    references: frozenset[str] = frozenset()
    comparisons: frozenset[str] = frozenset()
    closed: bool = False

    def reference(self, parent):
        return bool(parent) and not self.closed and parent not in self.references

    def comparison(self, parent):
        return self.reference(parent) and parent not in self.comparisons

    def project(self, version):
        if version.prior_version_id and not self.reference(version.prior_version_id):
            return version.model_copy(update={"prior_version_id": None})
        return version


def restrictions():
    """Read one snapshot per projection. An unavailable configured control hides all relationships."""
    path = os.environ.get("ALVARY_LINEAGE_RESTRICTIONS_FILE")
    if path is None:
        return Restrictions()

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate restriction key")
        return dict(pairs)

    try:
        file = Path(path)
        if not file.is_absolute() or not stat.S_ISREG(file.stat().st_mode):
            raise ValueError
        with file.open("rb") as stream:
            raw = stream.read(1048577)
        if len(raw) > 1048576:
            raise ValueError
        data = json.loads(raw.decode(), object_pairs_hook=unique)
        if not isinstance(data, dict) or set(data) != {"deny_reference", "deny_comparison"}:
            raise ValueError
        for ids in data.values():
            if not isinstance(ids, list) or not all(isinstance(v, str) and v and v.strip() == v for v in ids):
                raise ValueError
        return Restrictions(frozenset(data["deny_reference"]), frozenset(data["deny_comparison"]))
    except (OSError, ValueError, RecursionError):
        return Restrictions(closed=True)
