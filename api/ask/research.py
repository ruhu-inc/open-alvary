"""Finds the provisions an answer needs (measured in the 2026-12-28 trial on 80 questions).

Everything that can run together does: the user's own words are searched while a small model turns the
question into several short searches, then those run side by side, then the model sees what they found
beside each law's full list of sections and picks. It may ask for one more round of searches."""

from __future__ import annotations

from concurrent.futures import Executor

from api.ask.library import Library, LibraryError, Passage
from api.ask.model import Model, Spend

MAX_PASSAGES, MAX_LAWS, TOO_LONG = 16, 5, 8000
MAX_CHARS = 36_000  # about 11,000 tokens of law for the writer to read

PLAN = """You plan the search that finds the provisions a lawyer needs to answer a question about African law. You do not answer it.
Write 3 to 6 short keyword searches of the words a statute itself would use (for example: personal data breach notification).
Cover every part the question asks about: who may act, what must be done, time limits, amounts, exceptions, liability, penalties,
procedure, how to challenge it, and any defined word it turns on. Use the statute's likely terms where the question uses everyday
ones (sacked: termination of employment). If it follows an earlier question, make each search complete in itself.
Set only_rewords to true only when there is an earlier question and this message asks for nothing but the last answer again in another
form: shorter, simpler, translated, as a list, as a note or letter. Then leave the searches empty. If it asks anything new about the law, or
you are unsure, it is false."""
PLAN_TOOL = {
    "name": "searches",
    "description": "The searches to run.",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["only_rewords", "queries"],
        "properties": {"only_rewords": {"type": "boolean"}, "queries": {"type": "array", "items": {"type": "string"}, "maxItems": 6}},
    },
}  # fmt: skip
PICK = """A search has found passages that may help answer a question about African law. You are also given the full list of sections of
the laws it found. You do not answer the question. Choose what a careful lawyer would have to read before answering.
- Take the question part by part: who, what must be done, how, by when, how much, exceptions, who decides, what follows if not, and
  how to challenge it. For each part the question raises, choose the passage or section that settles it.
- keep: the letters of the passages found that bear on any part, most important first.
- add: the numbers of further sections from the lists. Think of the section next to one already found: the general rule before an
  exception, the rate after the charge, the deadline before the form of the appeal, the parallel grounds beside one ground.
- Leave out what is only on the same subject. Usually 2 to 10 in all, never more than 14.
- search_again: up to 3 new keyword searches, only if a part of the question is settled by nothing listed. Usually none.
- If nothing listed answers any part of the question, leave keep and add empty."""
PICK_TOOL = {
    "name": "choose",
    "description": "The passages and sections needed to answer.",
    "parameters": {
        "type": "object", "additionalProperties": False, "required": ["keep", "add", "search_again"],
        "properties": {
            "keep": {"type": "array", "items": {"type": "string"}},
            "add": {"type": "array", "items": {"type": "integer"}},
            "search_again": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
        },
    },
}  # fmt: skip


def letters(n: int) -> str:
    return chr(65 + n) if n < 26 else chr(64 + n // 26) + chr(65 + n % 26)


def run_searches(
    library: Library, queries: list[str], jurisdiction: str, pool: Executor, search=None
) -> list[list[Passage]]:
    """Each query's results; a search that fails is left out unless every one does."""
    waiting, out, failed = [pool.submit(search or library.search, q, jurisdiction) for q in queries], [], None
    for w in waiting:
        try:
            out.append(w.result())
        except LibraryError as e:
            failed = e
    if failed and not out:
        raise failed
    return out


def pick(library, model, spend, question, found, jurisdiction, pool, sure) -> tuple[list[Passage], list[str]]:
    """What to read, chosen from the passages found and the found laws' own lists of sections."""
    laws = weigh(found)[:MAX_LAWS]

    def contents(source_id: str) -> list[Passage]:
        try:
            return library.sections(source_id)
        except LibraryError:
            return []  # its passages still stand; only what the list would have added is lost

    lists = list(pool.map(contents, laws))
    shown = {letters(i): p for i, p in enumerate(found.values())}
    body = [f"Question: {question}", "", "Passages found:"]
    body += [f"[{k}] {p.citation} · {p.heading}\n{p.text[:600]}" for k, p in shown.items()]
    listed: list[Passage] = []
    held = {p.anchor_id: k for k, p in shown.items()}
    for parts in lists:
        if not parts:
            continue
        body += ["", f"Sections of {parts[0].title}:"]
        for p in parts:
            listed.append(p)
            mark = f" [found: {held[p.anchor_id]}]" if p.anchor_id in held else ""
            mark = mark or (" [too long to open]" if len(p.text) > TOO_LONG else "")
            body.append(
                f"{len(listed)}. {p.locator.replace('sec_', 's. ').replace('art_', 'art. ')} {p.heading[:140]}{mark}"
            )
    got = model.call(spend, PICK, "\n".join(body), PICK_TOOL, effort="medium")
    if not got:  # the finder gave nothing usable: the search's own order stands
        return list(found.values())[:8], []
    kept = [
        shown[k.strip("[] ").upper()]
        for k in got.get("keep") or []
        if isinstance(k, str) and k.strip("[] ").upper() in shown
    ]
    more = [listed[n - 1] for n in got.get("add") or [] if isinstance(n, int) and 0 < n <= len(listed)]
    more = [p for p in more if len(p.text) <= TOO_LONG]
    again = [q for q in got.get("search_again") or [] if isinstance(q, str) and q.strip()][:3]
    # The best results of the user's own words are kept last even when passed over, so a size limit drops them first.
    rest = [p for p in sure if kept or more]
    return list({p.anchor_id: p for p in kept + more + rest}.values()), again


def weigh(found: dict[str, Passage]) -> list[str]:
    """The laws found, those with the most and the highest passages first."""
    score: dict[str, float] = {}
    for i, p in enumerate(found.values()):
        score[p.source_id] = score.get(p.source_id, 0) + 1 / (3 + i)
    return sorted(score, key=lambda s: -score[s])


def merge(rounds: list[list[Passage]]) -> dict[str, Passage]:
    """All results, best places first, each once; definitions only after the provisions."""
    out: dict[str, Passage] = {}
    for place in range(max(map(len, rounds), default=0)):
        for r in rounds:
            if place < len(r):
                out.setdefault(r[place].anchor_id, r[place])
    ordered = sorted(out.values(), key=lambda p: "__def_" in p.locator)
    return {p.anchor_id: p for p in ordered[:40]}


def fit(passages: list[Passage], room: int = MAX_CHARS) -> list[Passage]:
    out, used = [], 0
    for p in passages[:MAX_PASSAGES]:
        if used + len(p.text) <= room or not out:
            out.append(p.but(text=p.text[:room]))
            used += len(p.text)
    return out


def research(
    library: Library,
    model: Model,
    spend: Spend,
    question: str,
    earlier: list[str],
    jurisdiction: str,
    pool: Executor,
    ahead=lambda laws: None,
    last=list,
):
    """Yields ("step", words) as it goes, then ("found", passages). ``ahead`` is told the
    laws found as soon as they are known, so work on them can start while the model chooses. ``last`` gives
    what the last answer rested on: a message that only wants that answer reworded is written from it again,
    with no search, and uses little."""
    yield "step", "Searching the published laws"
    before = "".join(f"Earlier question: {q[:500]}\n" for q in earlier[-3:])
    begun: set[str] = set()

    def search(query: str, where: str) -> list[Passage]:
        """Searches, and at once begins to read the sections of the laws it found: they are wanted next."""
        got = library.search(query, where)
        for law in weigh({p.anchor_id: p for p in got})[:2]:
            if law not in begun and len(begun) < MAX_LAWS + 1:
                begun.add(law)
                pool.submit(library.sections, law)
        return got

    first = pool.submit(search, " ".join([*earlier[-1:], question]), jurisdiction)
    plan = model.call(spend, PLAN, before + "Question: " + question, PLAN_TOOL, effort="low")
    if earlier and plan.get("only_rewords") is True:
        held = last()
        if held:
            yield "found", held
            return
    queries = [q for q in plan.get("queries") or [] if isinstance(q, str) and q.strip()][:6]
    try:
        own = first.result()
    except LibraryError:
        own = []
    rounds = [own, *run_searches(library, queries or [question], jurisdiction, pool, search)]
    found = merge(rounds)
    if not found:
        yield "found", []
        return
    ahead(weigh(found)[:MAX_LAWS])
    laws = list(dict.fromkeys(p.title for p in found.values()))
    yield "step", f"Reading {laws[0]}" + (f" and {len(laws) - 1} more" if len(laws) > 1 else "")
    sure = [p for p in own if "__def_" not in p.locator][:3]
    asked = before + question
    chosen, again = pick(library, model, spend, asked, found, jurisdiction, pool, sure)
    if again:
        yield "step", "Looking for what is still missing"
        new = merge(run_searches(library, again, jurisdiction, pool))
        fresh = {i: p for i, p in new.items() if i not in found}
        if fresh:
            both = {p.anchor_id: p for p in [*chosen, *fresh.values()]}
            second, _ = pick(library, model, spend, asked, both, jurisdiction, pool, ())
            chosen = list({p.anchor_id: p for p in [*second, *chosen]}.values()) if second else chosen
    yield "found", fit(chosen)
