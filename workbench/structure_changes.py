"""Reviewed tree operations and a coverage check independent of the structure builders."""

import re
from collections import Counter
from copy import deepcopy
from typing import NamedTuple

from workbench import structure_inventory
from workbench.serialize import SEPARATOR, Issue
from workbench.structure import JUDGMENT, Node, slug

LEVELS = {"section": 0, "subsection": 1, "paragraph": 2, "subparagraph": 3}
PREFIX = {"section": "sec", "subsection": "subsec", "paragraph": "para", "subparagraph": "subpara"}
PLAIN = frozenset(LEVELS) | {"article"}


def partition(text):
    """Account for every byte in every serialized unit exactly once, including inline openers.

    Inter-unit separators are serializer-owned. A parent sharing a unit with
    its child owns only the opening bytes up to that child's trimmed start.
    """
    leaves = text.serialized.leaves
    raw = text.serialized.text.encode()
    pieces = []
    for node in text.structure.nodes:
        if not 0 <= node.start < node.end <= len(raw):
            raise ValueError("Invalid provision bounds.")
        for off in (node.start, node.end):
            if off < len(raw) and raw[off] & 192 == 128:
                raise ValueError("A boundary divides a UTF-8 character.")
        if any(child.parent is not node or child.order != j for j, child in enumerate(node.children)):
            raise ValueError("Inconsistent parent or reading order.")
        if node.opens_at is not None:
            first = next((n for n in node.children if n.start > node.opens_at), None)
            if not first:
                raise ValueError("An inline label has lost its provision.")
            pieces.append((node.opens_at, first.start, node.locator))
        for index in node.leaves:
            leaf = leaves[index]
            start = leaf.start + node.trim.get(index, 0)
            end = min(node.end, leaf.end)
            if not node.start <= start < end:
                raise ValueError("A source unit lies outside the proposed provision.")
            pieces.append((start, end, node.locator))
    flat = sorted(pieces)
    ranges = []
    i = 0
    previous = 0
    for j, leaf in enumerate(leaves):
        if (
            raw[previous : leaf.start] != (SEPARATOR.encode() if j else b"")
            or raw[leaf.start : leaf.end] != leaf.text.encode()
        ):
            raise ValueError("The source evidence is inconsistent with the reviewed bytes.")
        if previous < leaf.start:
            ranges.append((previous, leaf.start, "@separator"))
        previous = leaf.end
        cursor = leaf.start
        while i < len(flat) and flat[i][0] < leaf.end:
            start, end, _ = flat[i]
            if start != cursor or end > leaf.end:
                raise ValueError("A source range has a gap or two owners.")
            ranges.append(flat[i])
            cursor = end
            i += 1
        if cursor != leaf.end:
            raise ValueError("A source range has no owner.")
    if i != len(flat):
        raise ValueError("A provision crosses an unassigned separator.")
    if raw[previous:] != b"\n":
        raise ValueError("The serializer terminator is missing or changed.")
    ranges.append((previous, len(raw), "@terminator"))
    return ranges


def _lookup(text, locator):
    node = next((n for n in text.structure.nodes if n.locator == locator), None)
    if not node:
        raise ValueError("Choose a part of this reading.")
    return node


def _index(parent, node):
    return next(i for i, n in enumerate(parent.children) if n is node)


def _order(parent):
    for i, child in enumerate(parent.children):
        child.order = i


def _end_at_own_words(text, node, limit):
    # Recover the previous end without including a separator between two units.
    leaves = text.serialized.leaves
    ends = [(min(leaves[i].end, limit), leaves[i].last_page) for i in node.leaves if leaves[i].start < limit]
    ends.extend((child.end, child.page_end) for child in node.children)
    if not ends:
        raise ValueError("The proposed parent would have no wording.")
    node.end, node.page_end = max(ends)


def reparent(text, locator, destination, kind):
    """Move one complete branch into its predecessor or back out one level."""
    node, target = _lookup(text, locator), _lookup(text, destination)
    parent = node.parent
    if (
        not parent
        or node.kind not in LEVELS
        or not isinstance(kind, str)
        or kind not in LEVELS
        or target.kind not in PLAIN | {"document", "part", "chapter"}
        or any(part is target for part in node.walk())
    ):
        raise ValueError("Choose compatible parts without a cycle.")
    if kind == "section":
        if target.kind not in {"document", "part", "chapter"} or not re.fullmatch(r"\d+[A-Z]?\.", node.label):
            raise ValueError("An outer section needs its own printed section number.")
    elif (
        target.kind not in PLAIN
        or LEVELS[kind] <= LEVELS.get(target.kind, 0)
        or not re.fullmatch(r"\([A-Za-z0-9]+\)|[A-Za-z0-9]+[.)]", node.label)
    ):
        raise ValueError("Choose an enclosing provision and a printed item number.")
    if kind == "subsection" and not re.fullmatch(r"\(\d+[A-Z]?\)", node.label):
        raise ValueError("A subsection needs its printed number in parentheses.")
    if any(n.kind in LEVELS and LEVELS[n.kind] <= LEVELS[kind] for n in node.children):
        raise ValueError("The selected level conflicts with a dependent item.")
    position = _index(parent, node)
    if parent is target:
        if node.kind == kind:
            raise ValueError("Choose a different level or parent.")
    elif position and parent.children[position - 1] is target:
        parent.children.pop(position)
        target.children.append(node)
        target.end, target.page_end = node.end, node.page_end
    elif (
        parent.parent is target
        and position == len(parent.children) - 1
        and parent.end == node.end
        and parent.opens_at is None
    ):
        parent.children.pop(position)
        _end_at_own_words(text, parent, node.start)
        target.children.insert(_index(target, parent) + 1, node)
    else:
        raise ValueError("Moving this branch would change the order of the printed words.")
    old = node.locator
    token = PREFIX[kind] + "_" + slug(node.label)
    new = token if kind == "section" else target.locator + "__" + token
    node.parent = target
    node.kind = kind
    node.depth = LEVELS[kind]
    for part in node.walk():
        if part is not node and not part.locator.startswith(old + "__"):
            raise ValueError("A descendant has an independent address. Review the branch separately.")
        part.locator = new + part.locator[len(old) :]
    _order(parent)
    _order(target)


def mark_scope(text, first, last, kind):
    """Keep the words of a consecutive run. Retire its false provision addresses."""
    begin, end = _lookup(text, first), _lookup(text, last)
    parent = begin.parent
    if not parent or parent is not end.parent or begin.order > end.order:
        raise ValueError("Choose a consecutive range under one parent in reading order.")
    nodes = parent.children[begin.order : end.order + 1]
    if not all(
        child.kind in PLAIN | {"title", "preamble", "notice", "opinion", "order"}
        for node in nodes
        for child in node.walk()
    ):
        raise ValueError("This scope includes a table, note or independent division.")
    if not isinstance(kind, str) or kind not in ("quotation", "notice", "schedule", "opinion"):
        raise ValueError("Choose a supported scope.")
    owner = parent
    label = ""
    source = text.serialized.text.encode()[begin.start : end.end].decode()
    if kind == "quotation":
        if begin.order and parent.children[begin.order - 1].kind in PLAIN:
            owner = parent.children[begin.order - 1]
        elif parent.kind not in PLAIN:
            raise ValueError("A quotation needs its introducing provision.")
        locator = owner.locator + "__quot_" + str(1 + sum(n.kind == "quotation" for n in owner.children))
    else:
        if parent.kind != "document":
            raise ValueError("Choose a top-level range for this scope.")
        if any(n.children or n.author for n in nodes):
            raise ValueError("This range has dependent items or attribution. Preserve them separately.")
        if kind == "schedule":
            found = re.match(
                r"(?i)(?:(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\s+schedule|schedule(?:\s+(?:\d+|[ivxlc]+))?)\b",
                source,
            )
            if not found:
                raise ValueError("Choose a printed schedule heading.")
            label = found[0]
            locator = "sch_" + slug(label)
        elif kind == "opinion":
            if text.rules_id != JUDGMENT or not re.search(
                r"\b(?:judgment|opinion|ruling)\b", source.splitlines()[0], re.I
            ):
                raise ValueError("Choose the printed opinion heading in a judgment.")
            locator = "op_" + str(1 + sum(n.kind == "opinion" for n in parent.children[: begin.order]))
        else:
            locator = "notice_" + str(1 + sum(n.kind == "notice" for n in parent.children[: begin.order]))
    indexes = sorted({i for top in nodes for n in top.walk() for i in n.leaves})
    if not indexes:
        raise ValueError("Choose a range with source evidence.")
    leaf = text.serialized.leaves[indexes[0]]
    replacement = Node(
        kind,
        locator,
        label,
        parent=owner,
        leaves=indexes,
        trim={indexes[0]: begin.start - leaf.start},
        start=begin.start,
        end=end.end,
        page_start=begin.page_start,
        page_end=end.page_end,
    )
    del parent.children[begin.order : end.order + 1]
    if owner is parent:
        parent.children.insert(begin.order, replacement)
    else:
        owner.children.append(replacement)
        owner.end, owner.page_end = replacement.end, replacement.page_end
        _order(owner)
    _order(parent)


def refresh(text):
    """Replace only diagnostics whose structural predicates are re-evaluated here."""
    from workbench.structure import (
        DRAFTING,
        GUARDED,
        UNMATCHED_AT_LEAST,
        UNMATCHED_SHARE,
        missing_sections,
    )

    nodes = text.structure.nodes
    by = {n.locator: n for n in nodes}
    issues = []
    entries = [n for n in nodes if n.kind == "contents_entry"]
    raw = text.serialized.text.encode()
    unmatched = []

    def scope(node):
        while node:
            if node.kind in ("schedule", "annex", "opinion", "order", "notice"):
                return node.locator
            if node.kind == "quotation":
                return False
            node = node.parent
        return None

    def numbering(node):
        return node.parent.locator if node.parent else None, (node.label or "").strip(". ").casefold()

    occurrences = Counter(numbering(n) for n in nodes if n.kind in ("section", "article"))
    for entry in entries:
        target = by.get(entry.target)
        leaf = text.serialized.leaves[entry.leaves[0]]
        if target is None:
            unmatched.append(
                Issue(
                    "warning",
                    "contents_unmatched",
                    leaf.page,
                    leaf.unit,
                    f"No matching provision for contents entry {entry.label}.",
                )
            )
        elif (
            target.start < entry.end
            or target.kind in ("quotation", "contents", "contents_entry")
            or (
                re.fullmatch(r"\d+[A-Za-z]?\.?", entry.label.strip())
                and not structure_inventory.names_item(raw, entry, target, by)
                and (
                    target.kind not in ("section", "article")
                    or numbering(entry)[1] != numbering(target)[1]
                    or scope(target) is False
                    or scope(entry) != scope(target)
                    or occurrences[numbering(target)] != 1
                )
            )
        ):
            raise ValueError("Relink the contradicted contents entry before saving.")
    issues.extend(unmatched)
    issues.extend(structure_inventory.destinations(text.serialized, text.structure.root))
    if (
        text.rules_id in GUARDED
        and len(unmatched) >= UNMATCHED_AT_LEAST
        and len(unmatched) >= len(entries) * UNMATCHED_SHARE
    ):
        issues.append(
            Issue(
                "error",
                "contents_mostly_unmatched",
                unmatched[0].page,
                unmatched[0].unit,
                "Most contents entries still have no matching provision.",
            )
        )

    # Preserve stable addresses (e.g. sec_3_2) when removing a false
    # provision. A suffix alone no longer implies a repeated number.
    def first_leaf(node):
        return text.serialized.leaves[next(i for part in node.walk() for i in part.leaves)]

    seen = {}
    repeated = set()
    for node in nodes:
        if node.kind not in ("section", "article") or not node.label:
            continue
        key = (node.kind, node.locator.split("__sec_")[0] if "__sec_" in node.locator else "", node.label)
        if key in seen:
            leaf = first_leaf(node)
            repeated.add(node.locator)
            message = (
                f"{node.label} occurs more than once ({seen[key]} and {node.locator}). Check both provisions."
            )
            issues.append(Issue("warning", "repeated_locator", leaf.page, leaf.unit, message))
            if len(repeated) == 1:
                issues.append(Issue("warning", "repeated_provision", leaf.page, leaf.unit, message))
        else:
            seen[key] = node.locator
    for n in nodes:
        previous = None
        for child in n.children:
            if child.kind != "section":
                continue
            match = re.match(r"\d+", child.label)
            if not match:
                continue
            number = int(match[0])
            if previous and number < previous[0]:
                leaf = first_leaf(child)
                issues.append(
                    Issue(
                        "warning",
                        "section_order",
                        leaf.page,
                        leaf.unit,
                        f"Section {child.label} follows section {previous[1]}",
                    )
                )
            previous = number, child.label
    replaced = {"contents_unmatched", "contents_mostly_unmatched", "contents_wrong", "contents_shared"}
    replaced.add("section_order")
    replaced.add("repeated_provision")
    drafting = DRAFTING.get(text.rules_id)
    if drafting is not None and drafting.unbroken:
        replaced.add("sections_missing")
        for node, message in missing_sections(text.structure.root):
            leaf = first_leaf(node)
            issues.append(Issue("warning", "sections_missing", leaf.page, leaf.unit, message))

    def keep(issue):
        if issue.code != "repeated_locator":
            return issue.code not in replaced
        match = re.search(r"\(published as ([^)]*)\)", issue.message)
        if not match:
            return False
        target = by.get(match[1])
        return target and target.kind not in ("section", "article")

    for items in (text.issues, text.structure.issues):
        items[:] = [i for i in items if keep(i)] + issues


def _attach(parent, node):
    """Move a whole printed branch. Preserve its internal links to its children."""
    old = node.locator
    if node.kind in LEVELS:
        new = parent.locator + "__" + PREFIX[node.kind] + "_" + slug(node.label)
    elif node.parent and old.startswith(node.parent.locator + "__"):
        new = parent.locator + old[len(node.parent.locator) :]
    else:
        raise ValueError("This branch has an independent address. Check it separately.")
    for child in node.walk():
        if child is not node and not child.locator.startswith(old + "__"):
            raise ValueError("The branch contains independently numbered material.")
        child.locator = new + child.locator[len(old) :]
    node.parent = parent
    parent.children.append(node)


def _printed(kind, raw, at, leaf):
    start = raw[at : leaf.end]
    pattern = {
        "section": rb"\d{1,8}[A-Z]?\.",
        "subsection": rb"\(\d{1,8}[A-Z]?\)",
        "paragraph": rb"\([a-zA-Z]{1,3}\)|[a-zA-Z]{1,3}[.)]",
        "subparagraph": rb"\([a-zA-Z0-9]{1,8}\)|[a-zA-Z0-9]{1,8}[.)]",
    }[kind]
    found = re.match(pattern + rb"(?=[ \t\n])", start)
    if not found:
        raise ValueError("Choose the beginning of the printed number or letter.")
    return found[0].decode()


def _check_opener(raw, outer, at, leaf, legacy):
    before = re.sub(r"(?<=\w)['’](?=\w)", "", raw[outer.start : at].decode())
    if (
        any(before.count(a) != before.count(b) for a, b in (("“", "”"), ("«", "»"), ("‘", "’")))
        or before.count('"') % 2
        or before.count("'") % 2
    ):
        raise ValueError("This line is inside quoted wording.")
    if legacy:
        return
    if re.search(r"\b(?:s|ss|sec|subsec|art|para|no|sch)\.[ \t]*$", before, re.I):
        raise ValueError("Check this inline cross-reference in its context.")
    # Avoid converting an ordinary inline cross-reference into a provision.
    if at != leaf.start and not re.search(r"(?:\n|[.!?;:—–-])[ \t]*$", before):
        raise ValueError("The printed marker must start a line or follow the end of a clause.")


def _next_number(previous, label):
    old = re.fullmatch(r"(\d{1,8})([A-Z]?)\.", previous.label.strip())
    if not old:
        return False
    prior = int(old[1])
    value = int(label[:-1].rstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    suffix = label[-2] if label[-2].isalpha() else ""
    return (value == prior + 1 and not suffix) or (
        value == prior and suffix and ord(suffix) == ord(old[2] or "@") + 1
    )


class Opening(NamedTuple):
    """Where a new provision would start, once every rule about that place has been met."""

    index: int
    leaf: object
    label: str
    locator: str
    parent: Node
    previous: Node | None
    branch: list
    limit: int


def _opening(text, at, kind, exception=False, *, legacy=False):
    if not isinstance(kind, str) or kind not in LEVELS or type(exception) is not bool:
        raise ValueError("Choose a supported provision level.")
    raw = text.serialized.text.encode()
    if type(at) is not int or not 0 < at < len(raw) or raw[at - 1] not in (9, 10, 32):
        raise ValueError("Choose the start of a printed provision.")
    leaves = text.serialized.leaves
    pair = next(((i, u) for i, u in enumerate(leaves) if u.start <= at < u.end), None)
    if not pair or pair[1].role != "text" or pair[1].joined:
        raise ValueError("Review tables, notes and joined pages in the page editor.")
    index, leaf = pair
    nodes = text.structure.nodes
    path = [n for n in nodes if n.start <= at < n.end]
    outer = next((n for n in path if n.kind in ("section", "article")), None)
    if not outer or any(n.start == at or n.kind not in PLAIN for n in path[path.index(outer) :]):
        raise ValueError("Choose a new boundary inside one numbered provision.")
    if any(n.kind in ("quotation", "table", "contents", "notice", "opinion") for n in path):
        raise ValueError("The selection is outside the operative text.")
    owner = path[-1]
    if index not in owner.leaves or at < leaf.start + owner.trim.get(index, 0):
        raise ValueError("The selected unit belongs to another provision.")
    label = _printed(kind, raw, at, leaf)
    _check_opener(raw, outer, at, leaf, legacy)
    level = LEVELS[kind]
    previous = next((n for n in reversed(path) if n.kind == kind), None)
    if kind == "section":
        if not previous or not re.fullmatch(r"sec_\d+[a-z]?(?:_\d+)?", previous.locator):
            raise ValueError("Review independently numbered divisions in their own scope.")
        if not _next_number(previous, label) and not exception:
            raise ValueError("A new section needs the next printed number or an explained exception.")
    if exception and kind != "section":
        raise ValueError("Only an outer section can use the numbering exception.")
    if previous:
        parent = previous.parent
        if not parent:
            raise ValueError("A numbered provision needs an enclosing part.")
        limit = previous.end
        branch = path[path.index(previous) :]
    else:
        # Insert the first child under its enclosing provision, before the
        # next sibling at this level. Never infer a missing intermediate item.
        parent = owner
        if LEVELS.get(parent.kind, 0) >= level:
            raise ValueError("Select a parent above the requested level.")
        following = next(
            (n for n in parent.children if n.start > at and LEVELS.get(n.kind, 0) <= level), None
        )
        limit = parent.end if not following else max(u.end for u in leaves if u.end <= following.start)
        if limit <= at:
            raise ValueError("This marker shares a unit with a separate provision.")
        branch = [owner]
    address = PREFIX[kind] + "_" + slug(label)
    locator = address if level == 0 else parent.locator + "__" + address
    if any(n.locator == locator for n in nodes):
        raise ValueError("That provision already exists in this scope.")
    if at != leaf.start and previous is None and parent.opens_at is not None:
        raise ValueError("This parent already has an inline opener.")
    return Opening(index, leaf, label, locator, parent, previous, branch, limit)


def starts(text, at, kinds=tuple(LEVELS)):
    """The levels at which a provision can start here: what start_provision itself would accept, so a
    screen never offers a correction that is then refused."""
    found = []
    for kind in kinds:
        try:
            _opening(text, at, kind)
            trial = deepcopy(text)
            start_provision(trial, at, kind)
            partition(trial)
            refresh(trial)
        except ValueError:
            continue
        found.append(kind)
    return found


def start_provision(text, at, kind="section", exception=False, *, legacy=False):
    """Partition direct ownership at the evidence without reserialising any unit.

    Split all open descendants of the old provision. Later complete branches
    travel with the new provision, retaining their own spans, pages and order.
    The separator between two units remains outside the two sibling spans.
    """
    index, leaf, label, locator, parent, previous, branch, limit = _opening(
        text, at, kind, exception, legacy=legacy
    )
    leaves = text.serialized.leaves
    level = LEVELS[kind]
    end_leaf = next(u for u in reversed(leaves) if u.start < limit)
    new = Node(
        kind,
        locator,
        label,
        parent=parent,
        depth=previous.depth if previous else level,
        start=at,
        end=limit,
        page_start=leaf.page,
        page_end=end_leaf.last_page,
    )
    if at != leaf.start and previous is None:
        parent.opens_at = leaf.start + parent.trim.get(index, 0)
    transferred = []
    held = {}
    for n in branch:
        for child in list(n.children):
            if at <= child.start < limit:
                if child.end > limit:
                    raise ValueError("The boundary would divide a dependent item.")
                transferred.append(child)
        n.children = [child for child in n.children if not at <= child.start < limit]
        _order(n)
        keep = []
        for i in n.leaves:
            start = leaves[i].start + n.trim.get(i, 0)
            if i == index or at <= start < limit:
                held[i] = max(at, start) - leaves[i].start
                if i == index and previous and at > start:
                    keep.append(i)
                else:
                    n.trim.pop(i, None)
            else:
                keep.append(i)
        n.leaves = keep
    if previous:
        for part in reversed(branch):
            _end_at_own_words(text, part, at)
    new.leaves = sorted(held)
    new.trim = {i: v for i, v in held.items() if v}
    for child in sorted(transferred, key=lambda n: n.start):
        if child.kind in LEVELS and LEVELS[child.kind] <= level:
            raise ValueError("The new provision would contain a peer or higher level.")
        _attach(new, child)
    _order(new)
    parent.children.append(new)
    parent.children.sort(key=lambda n: n.start)
    _order(parent)
    return new


def mark_list(text, first, last):
    """Convert false sibling provisions to printed list items under the preceding stem."""
    begin, end = _lookup(text, first), _lookup(text, last)
    parent = begin.parent
    if not parent or parent is not end.parent or not begin.order or begin.order > end.order:
        raise ValueError("Choose a consecutive list after its introducing provision.")
    owner = parent.children[begin.order - 1]
    if owner.kind not in PLAIN or LEVELS.get(owner.kind, 0) >= 3:
        raise ValueError("A list requires an introducing provision.")
    selected = parent.children[begin.order : end.order + 1]
    level = max(2, LEVELS.get(owner.kind, 0) + 1)
    for item in selected:
        if (
            item.kind not in PLAIN
            or not re.fullmatch(r"\([a-zA-Z0-9]+\)|[a-zA-Z0-9]+[.)]", item.label)
            or any(c.kind in LEVELS and LEVELS[c.kind] <= level for c in item.children)
        ):
            raise ValueError("Every item needs a printed label and compatible descendants.")
        item.depth = level
        item.kind = "paragraph" if level == 2 else "subparagraph"
        _attach(owner, item)
    del parent.children[begin.order : end.order + 1]
    owner.end, owner.page_end = end.end, end.page_end
    _order(owner)
    _order(parent)
