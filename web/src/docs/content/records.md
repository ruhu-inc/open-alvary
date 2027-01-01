---
title: Read a record and its text
description: A record's details, its official source, and its full text once cleared.
---

Every law in the catalogue is a **record**: its title, citation, type, legal status and official link. When the rights to its text are cleared, the record also has one or more **text versions** you can read in full.

OpenAlvary is not the publisher of these laws, regulations and judgments: the bodies that issue them publish them. A text version is a copy of the official text, checked against the official copy, and `canonical_url` links to the official copy at its publisher, which prevails where the two differ.

## Get a record

```curl
curl https://api.open.alvary.ai/api/v1/sources/ng-constitution-1999 \
  -H "Authorization: Bearer $OPEN_ALVARY_KEY"
```

```python
import os

import requests

record = requests.get(
    "https://api.open.alvary.ai/api/v1/sources/ng-constitution-1999",
    headers={"Authorization": f"Bearer {os.environ['OPEN_ALVARY_KEY']}"},
    timeout=30,
).json()
print(record["title"], record["legal_status"], record["canonical_url"])
```

```javascript
const record = await (
  await fetch("https://api.open.alvary.ai/api/v1/sources/ng-constitution-1999", {
    headers: { Authorization: `Bearer ${process.env.OPEN_ALVARY_KEY}` },
  })
).json();
console.log(record.title, record.legal_status, record.canonical_url);
```

What to look at:

| Field | Meaning |
|---|---|
| `id` | The record's ID. It never changes, so store it. The record's page on the website is `https://open.alvary.ai/sources/<id>`. |
| `canonical_url`, `url_kind` | The official source, and whether it is the `document` itself, the official `landing_page` for it, or an official listing (`discovery`). |
| `legal_status` | `current`, `historical`, `repealed`, `superseded` or `unknown`, as far as the catalogue has checked; `status_evidence` links the official proof when there is one. |
| `legal_status_detail`, `status_as_of`, `status_note` | The status in the reviewers' own terms, such as `partly_in_force` or `suspended`, the day a reviewer checked it, and what the check found. Left out when not recorded. |
| `catalogue_note` | A public caveat about the record, when there is one. Show it to your readers. |
| `has_full_text` | Whether a cleared text can be read (below). |
| `rights_status` | What may be done with the text. See [Rights and reuse](/docs/rights). |
| `publications` | Where the record was published: each gazette or official journal issue it appeared in, as a reviewer checked it. See below. Left out when none is checked. |
| `details` | What a reviewer confirmed of how the document was made. See [below](#reviewed-details). |

Every field is listed in the [reference](/docs/api/get-source).

### Where a record was published

`publications` lists each appearance of the record in a series, a gazette or an official journal, oldest first:

```json
"publications": [
  {
    "series": { "id": "xx-example-gazette", "name": "Example Official Gazette", "kind": "gazette" },
    "number": "12",
    "volume": "106",
    "date": "2019-04-30",
    "pages": "A45-A52"
  }
]
```

| Field | Meaning |
|---|---|
| `series` | The series: its ID, which never changes, the name it goes by now and its kind. |
| `name` | The series' name as printed on that issue, when recorded. A gazette that was renamed keeps one ID. |
| `number`, `second_number`, `volume`, `part`, `pages`, `notice` | As printed. A field left out was not recorded. |
| `issue` | The kind of issue: `ordinary`, `extraordinary`, `special` or `supplement`, when recorded. |
| `date` | The date printed, as precisely as it is printed: `2019`, `2019-04` or `2019-04-30`. |
| `language` | The language edition the issue printed, where it printed one only. |
| `url` | Where a republication can be read officially, when a reviewer checked one. |

Only the answer for one record has `publications`. Lists, searches and citation matches do not.

No `publications` does not mean the record was never published in a gazette. Reviewers link records to their series one at a time, and many are not linked yet. Law reports are not shown in this version.

[List a jurisdiction's series](/docs/api/list-series) gives the series OpenAlvary has checked and holds at least one public record of, and [Get a series](/docs/api/get-series) gives one, with its earlier names and the series it became. Neither says how much of a series is held: there is no count of records and no list of issues.

When a publication is added to a public record, corrected or removed, the [change feed](/docs/changes) has a `metadata_corrected` whose `changed_fields` includes `publications`. Get the record again for the new list.

### Reviewed details

`details` is what a reviewer confirmed of the document beside its text:

```json
"details": {
  "number": "Act No. 9",
  "form": "gazette_publication",
  "version": "As enacted",
  "steps": [
    { "kind": "passed", "name": "Passed by the Senate", "date": { "value": "2019-03-12", "precision": "day", "printed": null } },
    { "kind": "assented", "name": "Assented to by the President", "date": { "value": "2019-04-02", "precision": "day", "printed": null }, "signed_by": { "name": "Example Name", "office": "President" } },
    { "kind": "commenced", "name": "Commencement", "absent": "not_in_source" }
  ],
  "not_stated": ["bill"]
}
```

- `steps` are in the jurisdiction's own order. A step has a `date`, or `absent` with the reason there is none: `not_in_source` (this copy does not state it) or `unknown`.
- `not_stated` names the other details the reviewer looked for and this copy does not state. A detail neither given nor named was not recorded, which says nothing about the document.
- A commencement step is what the reviewed copy says. Whether the law is in force is `legal_status`.
- A judgment has its `court`, `case_numbers`, `judges`, `case_parties` and `outcome`. Where a name in the case is withheld, there is no `details` at all.

Only the answer for one record has `details`. Lists, searches and citation matches do not. The gazette is in `publications`, once it is checked.

## Find what replaced a law

[Get a record's history](/docs/api/get-relationships) tells you whether a record is current and how it relates to other records: the laws it repeals, amends or brings into force and the law it is made under, the later laws that repealed, amended or commenced it, the treaty or directive it transposes, domesticates, implements or ratifies (and, for a treaty or directive, the laws that do so), the records it cites and that cite it, and the instruments made under it. When the record has been repealed or replaced, `current` names the record in force in its place now, at the end of its line of repeals.

```curl
curl https://api.open.alvary.ai/api/v1/sources/ng-isa-2007/relationships \
  -H "Authorization: Bearer $OPEN_ALVARY_KEY"
```

```python
import os

import requests

history = requests.get(
    "https://api.open.alvary.ai/api/v1/sources/ng-isa-2007/relationships",
    headers={"Authorization": f"Bearer {os.environ['OPEN_ALVARY_KEY']}"},
    timeout=30,
).json()
if history["current"]:
    print("Read instead:", history["current"]["title"])
for link in history["items"]:
    print(link["kind"], link["title"], link["evidence_url"])
```

```javascript
const history = await (
  await fetch("https://api.open.alvary.ai/api/v1/sources/ng-isa-2007/relationships", {
    headers: { Authorization: `Bearer ${process.env.OPEN_ALVARY_KEY}` },
  })
).json();
if (history.current) console.log("Read instead:", history.current.title);
for (const link of history.items) console.log(link.kind, link.title, link.evidence_url);
```

{{example:get_relationships}}

Each link is seen from this record's side and cites the official text that makes it, usually the repealing, amending or transposing law. A kind and its `_by` form are the same link seen from each end:

| From this record's side | From the other record's side | Meaning |
|---|---|---|
| `repeals`, `amends`, `supersedes` | `repealed_by`, `amended_by`, `superseded_by` | It repealed, amended or replaced the other record. |
| `commences` | `commenced_by` | It brought the other record into force. |
| `made_under` | `enables` | It was made under the other record, its parent law. |
| `transposes`, `domesticates`, `implements`, `ratifies` | `transposed_by`, `domesticated_by`, `implemented_by`, `ratified_by` | It gives effect, in national law, to a treaty or a regional community's directive or instrument. |
| `cites` | `cited_by` | It refers to the other record. A citation says nothing about agreement or legal effect. |
| `cross_reference` | `cross_reference` | A reference between the two, shown the same way from either side. |

Links come 25 to a page (`limit` up to 100); pass `next_cursor` as `cursor` for the next, or ask for one `kind` only, such as `enables` for the instruments made under a law or `transposed_by` for the national laws that transpose a directive. Only links one step away are listed (depth 1), and only between public records that a reviewer has checked against that text, so a record may be repealed before its history shows by what.

## Sections a later law changed

A law in force can have sections that later laws substituted, repealed, amended in their words or renumbered, and new sections inserted between its own. A published text is the law as it was published, so its words can be out of date for those parts while the law stays in force. Where reviewers have recorded such a change, every read of a part it reaches says so:

- [Retrieve evidence](/docs/api/retrieve-evidence), [Check cited parts](/docs/api/check-currentness) and [Get one part of a text exactly](/docs/api/get-anchor) give `unapplied_changes`, the changes the text you read may not include, newest first and at most five, with `unapplied_changes_total`. The first is also in `warnings`, and Check cited parts adds a line to `currentness.reasons`.
- [Search published texts](/docs/search#search-published-texts) gives each hit's `unapplied_changes_total`.
- [Get a record](/docs/api/get-source) gives `changes_summary`: how many changes, the parts they touch and how many no published text includes, before you read any part.
- [Get a record's changes](/docs/api/get-legal-changes) lists every change, newest first, with whether each published text includes it; `locator` gives only those that reach one part. MCP: `get_legal_changes`.

Each change says what was done (`effect`), to which parts (`affected`), by which law and provision (`amending_citation`, `amending_provision`, and `amending_anchor_id` where the amending law is published here), from when (`effective_from`, and `timing` relative to the date you asked about), whether this text includes it (`in_this_text`), and all of it in one `statement` ready to show, such as "S. 2 was substituted by Finance Act 2024, s. 3, from 1 March 2024; this text does not include the change."

Where a reviewer recorded them, `amending_words` in [Get a record's changes](/docs/api/get-legal-changes) gives the amending law's own words, such as the new wording of a section. They are given beside the published text, never merged into it, and the amending law may itself have been changed since: compare them with the official copy at `evidence_url`. A change without them is still a change: read it at `amending_anchor_id` or `evidence_url`.

`in_this_text` is the reviewed answer for that one text. Two texts with the same words, such as two editions of a law, are answered each on its own: an answer for one is never read as an answer for the other. `unknown` means no one has checked that text. No `unapplied_changes`, a `changes_summary` with nothing missing or no `X-Unapplied-Changes` header does not show that every change to the law has been recorded, or that the text is current: changes not yet reviewed are not counted.

A change reaches the part it names, the parts inside it and the parts that hold it: a change to s. 5(2) is reported when you read s. 5. A section inserted after s. 41 is reported when you read s. 41. A text recorded as including a change isn't reported for it, except when you ask about a date before the change took effect.

> Note: A repealed part may no longer be in force, and the words of any other changed part may not be current. A later law may affect the part read, a part inside it, its numbering or a part next to it. Read each change's recorded effect, the parts it names, its date and whether the text read includes it. For one part, ask [Check cited parts](/docs/api/check-currentness). `currentness` gives a `state` and a `basis`: a `basis` of `record` is the status of the whole record, and does not establish the status of one part. The answer for s. 41 doesn't establish the status of a s. 41A inserted after it. Where a change may have altered the words you read, don't present them as the current law: read the amending provision. Tell your users of every such change.

### Words put into another law

An amending law puts words into a main law. When a later law changes those words, it is the main law that changes: the amending law's own text stays as it was published. So the change is listed on both records, by one `event_id`. On the main law its `relation` is `direct`. On the amending law it is `on_words_put_in`, with the main law in `amended_law`, and it is not in that record's `changes_summary` or in the `unapplied_changes` of its parts. `affected` then names the part of the main law.

This works where the main law has no public record: `amended_law` gives its name as cited, and there is no `amended_work_id`.

## Case law: citations and treatment

A judgment's history also lists, paragraph by paragraph, the provisions and the judgments it cites. Each comes from the judgment's published text: we read the citations in each numbered paragraph, and a reviewer confirms each one against the paragraph before it is listed. Nothing is guessed: a citation we read but no one has confirmed is not listed.

To find the judgments that cite a provision, ask the provision's record for `cited_by` with the provision's `locator` (from the text's [structure](#parts-chapters-and-sections)). A locator includes the parts within it, so `sec_2` also finds citations of `sec_2__subsec_1`:

```curl
curl "https://api.open.alvary.ai/api/v1/sources/ng-data-protection-act-2023/relationships?kind=cited_by&locator=sec_2" \
  -H "Authorization: Bearer $OPEN_ALVARY_KEY"
```

```python
import os

import requests

citing = requests.get(
    "https://api.open.alvary.ai/api/v1/sources/ng-data-protection-act-2023/relationships",
    params={"kind": "cited_by", "locator": "sec_2"},
    headers={"Authorization": f"Bearer {os.environ['OPEN_ALVARY_KEY']}"},
    timeout=30,
).json()
for link in citing["items"]:
    print(link["title"], link["citing_pinpoint"], "cites", link["cited_pinpoint"])
```

```javascript
const url = new URL("https://api.open.alvary.ai/api/v1/sources/ng-data-protection-act-2023/relationships");
url.search = new URLSearchParams({ kind: "cited_by", locator: "sec_2" });
const citing = await (await fetch(url, { headers: { Authorization: `Bearer ${process.env.OPEN_ALVARY_KEY}` } })).json();
for (const link of citing.items) console.log(link.title, link.citing_pinpoint, "cites", link.cited_pinpoint);
```

Each citation names the citing paragraph (`citing_locator`, and `citing_pinpoint` such as `[12]` or `op. 2 [4]` for a later opinion's paragraph) and the part it cites (`cited_locator` and `cited_pinpoint`, such as `s. 2(1)`; absent when the paragraph cites the record as a whole, or its pinpoint names no part of a public text). While the citing judgment's text is public, `printed` gives the citation as the paragraph writes it and `quote` the paragraph's words (the sentences around the citation, for a long paragraph). `review` says who confirmed it, in what role and when; confirming a citation is a check of fact, so its `level` is `structural`. On a judgment, `kind=cites` lists what it cites, and `locator=para_12` what one paragraph cites.

How a judgment treats another judgment is not listed in its history, because it is rarely one fact about two whole cases. A majority may follow one point of a case and distinguish another, a dissent may reject it, and a later court may reverse only the order. [Get how judgments treat one another](/docs/api/get-treatment-findings) lists each of these as its own finding on a citation:

| Group | What a finding says |
|---|---|
| `treatments` | The `opinion` (`majority`, `concurrence`, `dissent`, `plurality`, `order` or `unknown`), the citing paragraph (`citing_locator`), the passage of the cited judgment it is about (`cited_locator`), the `issue`, the `treatment` (`follows`, `applies`, `distinguishes`, `doubts` or `overrules`) and its `direction`. An overruling is recorded only from the majority. |
| `procedure` | What a later court did to the order (`outcome`: `affirmed`, `reversed`, `varied`, `remitted` or `dismissed`) and to how much of it (`order_scope`). This is not a view of the law. |
| `unresolved` | A finding with no conclusion: reviewers disagree (`contested`), or what it rested on changed and it has not been assessed again (`unassessed`). |

A finding may be limited to one `forum` and `matter`, and carries the day it was assessed (`assessed_on`). Each was proposed by one reviewer and approved by another who stated a legal qualification. The three groups are never merged into one verdict.

> Note: A citation that is not listed has no finding recorded. That is not a finding that the cited judgment is good law. A treatment is never inferred from a citation: a judgment that cites another may agree with it, disagree or neither. An overruled judgment is not repealed, so `current` stays empty and its `legal_status` is unchanged.

Findings are not in the [change feed](/docs/changes). The earlier `treatment_recorded` changes are closed: see [Changelog](/docs/changelog).

### What a judgment decided, and where it has authority

[Get what a judgment decided](/docs/api/get-propositions) lists a judgment's reviewed propositions in the order of its paragraphs. A proposition is one passage, in the judgment's own words (`quote`), where one `opinion` decides one `issue`. Its `role` says whether the passage is a `holding`, is said in passing (`obiter`) or is `other`. The list is not a summary of the case, and a passage that is not listed has not been reviewed.

[Get a proposition's authority in a court](/docs/api/get-proposition) answers three questions apart, as of today. Name the court with `forum` (its ID in the [court register](/docs/jurisdictions)) and, when it matters, `matter`.

| Answer | What it says | When the evidence stops |
|---|---|---|
| `decided` | The passage, its opinion, role and issue. | `unassessed`, without the words, when the paragraph no longer holds the passage or the proposition was withdrawn. |
| `court_relation` | How the court that decided it bears on the court you named, from the court register alone, and whether earlier decisions bind at all there (`precedent_binds`). | `unknown`. Without `forum`, `no_forum`: only what the register says in general. |
| `applies_here` | Whether this proposition carries that authority in that court: `binding`, `persuasive`, `not_binding` or `unresolved`. | `unassessed`, unless this proposition has its own reviewed assessment for that court, matter and day. |

> Note: None of the three is worked out from another. A binding court does not make a passage binding, and silence does not mean the passage still stands. For how later judgments treat it, read the findings above.

The reviewers' own summary of a passage and their reasons are not published. Only the judgment's words are.

## Regional instruments and treaties

Which bodies a country belongs to, and the court registers, are in [Jurisdictions, bodies and courts](/docs/jurisdictions).

A regional body's instrument, such as an OHADA Uniform Act or an ECOWAS directive, has `regional` on its record ([Get a record](/docs/api/get-source)), on its [anchors](/docs/api/get-anchor) and on each evidence unit from it:

| Field | Meaning |
|---|---|
| `organ` | The organ that adopted it, such as the Council of Ministers. |
| `legal_effect` | `directly_applicable` (it applies in the members as it stands), `requires_transposition` (it binds the members as to its result, through national law), `binding_on_addressees` (it binds the member states it is addressed to) or `non_binding`. |
| `member_states` | The member states it binds. Empty means every member. |
| `transposition_deadline` | The date by which members must transpose it, when one is set. |

A treaty, convention, protocol, charter or agreement between states has `document_type` `treaty`, so `type=treaty` finds them. It has `treaty` instead: `adopted_by`, `depositary`, `entered_into_force` and `authentic_languages`, and on the record and its anchors, `parties`. Each party gives the dates it `signed`, `ratified`, `acceded` and `denounced` the treaty, when recorded, its `reservations`, and `domesticated_by`: the acts of that state that a checked link records as domesticating the treaty. Signature alone never binds a state. An empty `parties` list means none is recorded yet, never that the treaty has none.

A party list may leave a state out. Once a reviewer has checked the list against the depositary's status list, the record and its anchors give `parties_complete_as_of`, the date the list is complete as of, and `parties_complete_evidence`, where that is shown. Until then, or after that date, a state missing from the list is not taken to be a non-party: whether the treaty binds it is `unknown`. An evidence unit carries the treaty's status without its parties or their completeness.

A date gives its `precision` (`day`, `month` or `year`) and, when the record keeps it, the date as `printed`. Records of other kinds have neither `regional` nor `treaty`.

## Read the text

[Get a record's texts](/docs/api/get-versions) returns the record's cleared text versions, in full:

```curl
curl https://api.open.alvary.ai/api/v1/sources/ng-constitution-1999/versions \
  -H "Authorization: Bearer $OPEN_ALVARY_KEY"
```

Texts appear as their rights are cleared and a reviewer has checked them against the official file. Until then a record's answer has no versions and a `notice` saying why:

```json
{
  "items": [],
  "rights": { "status": "RIGHTS_UNDER_REVIEW", "...": "..." },
  "structure": [],
  "notice": "No version has passed both rights and content review."
}
```

To find records with a text, search or list with `access=open`, or watch [coverage](/docs/api/get-coverage)'s `open_full_text_sources`.

### What a version contains

| Field | Meaning |
|---|---|
| `canonical_text` | The full text. |
| `content_hash` | The SHA-256 of `canonical_text` in UTF-8. Check your copy against it. |
| `canonical_url`, `retrieved_at` | The official file it was read from, and when. |
| `effective_from`, `effective_until` | When this text applies, when known. |
| `verification_status`, `content_verifier`, `content_verified_at` | Whether, by whom and when it was checked against the official file. |
| `expression_id`, `expression_authority` | The language edition the text belongs to, and what that edition is worth as law ([below](#language-editions)). |

### Parts, chapters and sections

`structure` lists the parts, chapters, sections and other divisions of each text, in order. Each one gives `start_byte` and `end_byte`: byte positions in the UTF-8 encoding of `canonical_text`, not character positions. Slice the bytes, then decode:

```python
import hashlib
import os

import requests

answer = requests.get(
    "https://api.open.alvary.ai/api/v1/sources/ng-constitution-1999/versions",
    headers={"Authorization": f"Bearer {os.environ['OPEN_ALVARY_KEY']}"},
    timeout=30,
).json()
if not answer["items"]:
    raise SystemExit(answer["notice"])  # no cleared text yet
version = answer["items"][0]
data = version["canonical_text"].encode("utf-8")
assert hashlib.sha256(data).hexdigest() == version["content_hash"]

for node in answer["structure"]:
    if node["version_id"] == version["id"] and node["kind"] == "section":
        print(node["locator"], data[node["start_byte"] : node["end_byte"]].decode("utf-8")[:80])
```

```javascript
import { createHash } from "node:crypto";

const answer = await (
  await fetch("https://api.open.alvary.ai/api/v1/sources/ng-constitution-1999/versions", {
    headers: { Authorization: `Bearer ${process.env.OPEN_ALVARY_KEY}` },
  })
).json();
if (answer.items.length === 0) throw new Error(answer.notice); // no cleared text yet
const version = answer.items[0];
const data = new TextEncoder().encode(version.canonical_text);
const hash = createHash("sha256").update(data).digest("hex");
if (hash !== version.content_hash) throw new Error("text changed in transit");

for (const node of answer.structure) {
  if (node.version_id === version.id && node.kind === "section") {
    console.log(node.locator, new TextDecoder().decode(data.slice(node.start_byte, node.end_byte)).slice(0, 80));
  }
}
```

`parent_id` says which division a node sits in, and `page` which page of the official file it starts on, when known.

## Read one text or one part

Get a record's texts gives every text with its structure in one answer. To read one text, or one part of it, use these routes. Each takes an ID from an answer you already have:

| Route | Answers | IDs from |
|---|---|---|
| [`/versions/{version_id}/text`](/docs/api/get-version-text) | The text alone, as `text/plain; charset=utf-8`: exactly the bytes whose SHA-256 is its `content_hash`, which every offset refers to. | A version's `id` in [Get a record's texts](/docs/api/get-versions), or `version.id` in a `text_version_published` change |
| [`/versions/{version_id}/structure`](/docs/api/get-version-structure) | The text's parts in document order, 100 a page by default (`limit` up to 500), continued with `next_cursor`. Each part's `id` is its anchor. | The same |
| [`/anchors/{anchor_id}`](/docs/api/get-anchor) | One part exactly: its `text`, its span (`start_byte`, `end_byte`), the `span_hash` of its bytes, a `citation` such as `s. 23(1)(a)`, the `official_url` and the attribution its rights record asks for. The words are never shortened. | A part's `id` in a structure, or `anchor_id` in a passage, an evidence unit or a resolved citation |

```curl
curl "https://api.open.alvary.ai/api/v1/anchors/$ANCHOR_ID" \
  -H "Authorization: Bearer $OPEN_ALVARY_KEY"
```

{{example:get_anchor}}

### Check a copy without downloading it again

Each of these answers has an `ETag`. For a text, it is the text's `content_hash` in quotes. Keep it with your copy, and send it back as `If-None-Match`:

```python
import os

import requests

anchor_id = "nod_…"  # from a structure, a passage or an evidence unit
etag = '"…"'  # the ETag you kept with your copy
response = requests.get(
    f"https://api.open.alvary.ai/api/v1/anchors/{anchor_id}",
    headers={"Authorization": f"Bearer {os.environ['OPEN_ALVARY_KEY']}", "If-None-Match": etag},
    timeout=30,
)
if response.status_code == 304:
    print("Unchanged and still public")
elif response.status_code in (404, 410):
    print("No longer public: stop serving it")
else:
    response.raise_for_status()
    etag, part = response.headers["ETag"], response.json()
```

`304` means your copy is unchanged and still public: the same check runs as for a full answer. It counts as a request but sends no bytes, so it uses none of your [data a day](/docs/plans#how-limits-are-counted). `404` means the text or part is not public; `410` [`withdrawn`](/docs/errors#withdrawn) means it was public and was withdrawn for a reason that may be told. Either way, stop serving it. A text or part too large for one answer is refused with `413` [`result_too_large`](/docs/errors#result_too_large): read a large text a part at a time.

## Language editions

A law published in several languages has one **edition** per language, with the ID `<record id>:<language>`. [Get a record's editions](/docs/api/get-expressions) lists the editions that have a text, and says what each is worth as law, as the record states it:

```curl
curl https://api.open.alvary.ai/api/v1/sources/ng-constitution-1999/expressions \
  -H "Authorization: Bearer $OPEN_ALVARY_KEY"
```

```python
import os

import requests

editions = requests.get(
    "https://api.open.alvary.ai/api/v1/sources/ng-constitution-1999/expressions",
    headers={"Authorization": f"Bearer {os.environ['OPEN_ALVARY_KEY']}"},
    timeout=30,
).json()
for edition in editions["items"]:
    print(edition["language"], edition["authority"], edition["preferred_version_id"])
if editions["language_rule"]["status"] == "stated":
    print("Where the versions differ:", editions["language_rule"]["rule"])
```

```javascript
const editions = await (
  await fetch("https://api.open.alvary.ai/api/v1/sources/ng-constitution-1999/expressions", {
    headers: { Authorization: `Bearer ${process.env.OPEN_ALVARY_KEY}` },
  })
).json();
for (const edition of editions.items) console.log(edition.language, edition.authority);
```

| `authority` | Meaning |
|---|---|
| `authoritative` | The only authoritative text. |
| `equally_authentic` | One of several equally authentic texts. |
| `official_translation` | A translation published officially. It is not the authoritative text. |
| `unofficial_translation` | A translation with no official standing. |
| `machine_translation` | A machine translation. |
| `unknown` | Nothing recorded says. Don't assume either way. |

`authority_evidence` says where the authority is stated, when that is recorded. Its `source` is `document` (the official file itself, with the `page` and the words in `quote`), `external` (another instrument, at `url`), `registry` (a registry), `manifest` (the manifest of the collection the file came from) or `reviewer` (the reviewer recorded it).

`language_rule` is the law's own rule for which version prevails where its language versions differ. When `status` is `stated`, `rule` gives it as the law states it, `prevails` names the language whose version prevails (absent when the rule names none, as when every version is equally authentic), and `provision` and `evidence` say where it is stated. `not_stated` means the reviewed copy states no such rule; `not_applicable` means the reviewer recorded that no such rule applies to this instrument; `unknown` means nothing is recorded. `evidence` takes the same form as `authority_evidence`.

`preferred_version_id` is the text to read when you give no date. It is a reading default, never a claim that its edition is authoritative. Every text from [Get a record's texts](/docs/api/get-versions) carries its `expression_id` and `expression_authority`; pass `expression_id` there to get one edition's texts.

## Cite and link

When you show a record, link the official source (`canonical_url`) and the record's page on the website, and give the citation as recorded. If you show a text, follow its rights: see [Rights and reuse](/docs/rights). If it is a translation, or its authority is `unknown`, say so beside it.
