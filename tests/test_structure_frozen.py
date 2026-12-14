"""The structure rules as they stand, frozen (Z1 of docs/architecture/structure-rules-new-jurisdictions-plan.md).

New jurisdictions get new rules ids and new profile fields whose defaults are today's values; nothing that reads
a live document may change (G1). This test holds a snapshot of every value the rules are made of:
- every field of the 22 profiles (`DRAFTING`, `ARTICLE_STYLES`);
- every module-level pattern, string, number, tuple, set, dict and profile in `workbench/structure.py`, which
  includes `RULES` and `GUARDED`;
- the four builders without a profile (Rwanda's laws and treaties, OHADA, judgments): the source of each class,
  fingerprinted, and the `re` calls inside their methods, listed.

An entry may be added (a new rules id, a new field with today's value as default, a new constant); an entry may
never change or go. Where a change is meant (moving a method's pattern to module level, unchanged), write the
snapshot again and let its diff show the change:

    STRUCTURE_FROZEN_WRITE=1 .venv/bin/python -m pytest tests/test_structure_frozen.py
"""

import ast
import dataclasses
import enum
import hashlib
import inspect
import json
import os
import re
import textwrap
import types
from pathlib import Path

from workbench import structure

SNAPSHOT = Path(__file__).parent / "fixtures" / "structure-rules-frozen.json"
UNPROFILED = {
    structure.RW_LAW: structure.RwandaBuilder,
    structure.RW_TREATY: structure.TreatyBuilder,
    structure.OHADA_UNIFORM_ACT: structure.UniformActBuilder,
    structure.JUDGMENT: structure.JudgmentBuilder,
}
VALUES = (re.Pattern, str, int, float, bool, tuple, list, set, frozenset, dict)


def frozen(value):
    """A value as plain JSON that compares equal exactly when the value would read a text the same way."""
    if isinstance(value, re.Pattern):
        return {"re": value.pattern, "flags": int(value.flags)}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields = {f.name: frozen(getattr(value, f.name)) for f in dataclasses.fields(value)}
        return {"dataclass": type(value).__name__, "fields": fields}
    if isinstance(value, enum.Enum):
        return {"enum": f"{type(value).__name__}.{value.name}"}
    if isinstance(value, dict):
        return {"dict": {json.dumps(frozen(k), sort_keys=True): frozen(v) for k, v in value.items()}}
    if isinstance(value, set | frozenset):
        return {"set": sorted((frozen(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))}
    if isinstance(value, tuple | list):
        return [frozen(v) for v in value]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if callable(value):
        return {"callable": getattr(value, "__qualname__", repr(value))}
    raise TypeError(f"no frozen form for {type(value).__name__}: {value!r}")


def module_values() -> dict:
    out = {}
    for name, value in vars(structure).items():
        if name.startswith("__") or isinstance(value, types.ModuleType | type):
            continue
        profile = dataclasses.is_dataclass(value) and not isinstance(value, type)
        if profile or isinstance(value, VALUES):
            out[name] = frozen(value)
    return out


def builder_values(cls: type) -> dict:
    """A class's source, fingerprinted, and the `re` calls in its body, as written."""
    source = textwrap.dedent(inspect.getsource(cls))
    calls = []
    for member in ast.parse(source).body[0].body:  # methods and class attributes alike
        where = getattr(member, "name", "class")
        for node in ast.walk(member):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "re"
            ):
                calls.append(f"{where}: {' '.join(ast.get_source_segment(source, node).split())}")
    return {
        "class": cls.__name__,
        "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "re_calls": calls,
    }


def snapshot() -> dict:
    profiles = {**structure.DRAFTING, **structure.ARTICLE_STYLES}
    return {
        "profiles": {rules_id: frozen(profile) for rules_id, profile in sorted(profiles.items())},
        "builders": {rules_id: builder_values(cls) for rules_id, cls in sorted(UNPROFILED.items())},
        "module": dict(sorted(module_values().items())),
    }


# What may grow: the sections and the module's names, each profile's fields (a new field, today's value its
# default), the registries of rules ids, and the guarded ids. Everything else must stay exactly as it is.
GROWS = {
    "",
    "/profiles",
    "/builders",
    "/module",
    "/module/RULES/dict",
    "/module/DRAFTING/dict",
    "/module/ARTICLE_STYLES/dict",
}
GROWING_LISTS = {"/module/GUARDED"}


def lost(stored, current, path: str = "") -> list[str]:
    """Where `current` changed or dropped what `stored` holds."""
    if isinstance(stored, dict) and isinstance(current, dict):
        grows = path in GROWS
        if not grows and stored.keys() != current.keys():
            return [f"{path}: keys {sorted(stored)} became {sorted(current)}"]
        found = []
        for key, value in stored.items():
            if key not in current:
                found.append(f"{path}/{key}: gone")
            elif key == "fields" and "dataclass" in stored:
                found += lost_fields(value, current[key], f"{path}/fields")
            else:
                found += lost(value, current[key], f"{path}/{key}")
        return found
    if isinstance(stored, list) and isinstance(current, list):
        if path in GROWING_LISTS:
            return [f"{path}: {json.dumps(v)} gone" for v in stored if v not in current]
        if len(stored) != len(current):
            return [f"{path}: {len(stored)} items became {len(current)}"]
        return [
            change
            for i, (a, b) in enumerate(zip(stored, current, strict=True))
            for change in lost(a, b, f"{path}/{i}")
        ]
    return (
        []
        if stored == current
        else [f"{path}: {json.dumps(stored)[:200]} became {json.dumps(current)[:200]}"]
    )


def lost_fields(stored: dict, current: dict, path: str) -> list[str]:
    """A profile's fields: new ones may be added; every field it had keeps its value."""
    found = []
    for name, value in stored.items():
        found += (
            [f"{path}/{name}: gone"] if name not in current else lost(value, current[name], f"{path}/{name}")
        )
    return found


def test_every_rules_id_is_frozen():
    current = snapshot()
    held = set(current["profiles"]) | set(current["builders"])
    assert set(structure.RULES.values()) <= held, set(structure.RULES.values()) - held


def test_the_four_builders_without_a_profile_hold_twenty_patterns_in_their_methods():
    """Z1 covers them by the class fingerprint; the count says where to look when one is moved."""
    counts = {v["class"]: len(v["re_calls"]) for v in snapshot()["builders"].values()}
    assert counts == {"RwandaBuilder": 4, "TreatyBuilder": 6, "UniformActBuilder": 7, "JudgmentBuilder": 3}


def test_the_structure_rules_are_unchanged():
    current = snapshot()
    if os.environ.get("STRUCTURE_FROZEN_WRITE"):
        SNAPSHOT.write_text(json.dumps(current, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    stored = json.loads(SNAPSHOT.read_text())
    changes = lost(stored, current)
    assert not changes, (
        f"{len(changes)} structure rule value(s) changed or went (G1: add new fields and ids, never edit):\n"
        + "\n".join(changes[:40])
    )


# --- the test can fail ----------------------------------------------------------------------------------------
# Each change below is made in memory only (monkeypatch undoes it), to show the snapshot sees it.


def changes_after(monkeypatch, name, value):
    monkeypatch.setattr(structure, name, value)
    return lost(json.loads(SNAPSHOT.read_text()), snapshot())


def test_an_edited_pattern_is_caught(monkeypatch):
    found = changes_after(
        monkeypatch, "CHAPTER", re.compile(structure.CHAPTER.pattern + "|one", structure.CHAPTER.flags)
    )
    assert found and all(f.startswith("/module/CHAPTER") for f in found)


def test_an_edited_profile_field_is_caught(monkeypatch):
    drafting = dict(structure.DRAFTING)
    rules_id = next(iter(drafting))
    field = dataclasses.fields(drafting[rules_id])[0].name
    drafting[rules_id] = dataclasses.replace(drafting[rules_id], **{field: "an edited value"})
    found = changes_after(monkeypatch, "DRAFTING", drafting)
    assert any(f"/fields/{field}" in f for f in found)


def test_a_new_rules_id_and_a_new_constant_are_allowed(monkeypatch):
    monkeypatch.setattr(structure, "ZZ_NEW_CONSTANT", re.compile("new"), raising=False)
    assert changes_after(monkeypatch, "RULES", {**structure.RULES, ("zz", "act"): "zz-act-1"}) == []


def test_a_removed_or_retargeted_rules_id_is_caught(monkeypatch):
    rules = dict(structure.RULES)
    key = next(iter(rules))
    assert changes_after(monkeypatch, "RULES", {k: v for k, v in rules.items() if k != key})
    assert changes_after(monkeypatch, "RULES", {**rules, key: "another-rules-1"})


def test_a_guarded_id_may_be_added_but_not_removed(monkeypatch):
    assert changes_after(monkeypatch, "GUARDED", (*structure.GUARDED, "zz-act-1")) == []
    assert changes_after(monkeypatch, "GUARDED", structure.GUARDED[1:])


def test_a_new_profile_field_is_allowed_and_an_edited_builder_is_caught():
    stored = json.loads(SNAPSHOT.read_text())
    current = json.loads(SNAPSHOT.read_text())
    profile = next(iter(current["profiles"].values()))
    profile["fields"]["zz_new_setting"] = False
    assert lost(stored, current) == []
    builder = next(iter(current["builders"].values()))
    builder["source_sha256"] = "0" * 64
    builder["re_calls"][0] = builder["re_calls"][0] + " "
    assert len(lost(stored, current)) == 2
