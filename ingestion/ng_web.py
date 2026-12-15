"""Nigerian rules published only as a web page, as review documents (owner, 2026-12-16: every fetched file
into staging, ready for review).

The Securities and Exchange Commission puts most of its circulars on its site as pages with no PDF, and
the State House one Executive Order. FILES names the pages that are such texts, each read by eye and
sorted under the rule the owner set for the Central Bank's circulars (2026-12-08): those that set a rule,
a fee, a form or a standing duty are kept; notices of events, tenders, courses, sanctions lists, sales of
forms and reminders of a deadline, and pages that only announce a rule printed in a PDF of its own, are
not. Nothing else of these sources' pages is read.

Each page is one document, its words as published (ingestion.web_files), every page flagged as read once.
Its title, date and publisher are suggested from the listing, for the reviewer to confirm. The documents
go into Nigeria's collection in the layout of its other files (ingestion.nicn.BucketCollection)."""

import json

from ingestion import ng_documents, web_files

COUNTRY = "ng"
PIPELINE = "ng-web-2026-12-16.1"
SOURCES = frozenset({"statehouse"})  # its PDFs, it has none, are not prepared by ng_documents

# The pages that are a rule's own text, and the kind each is: the listing calls every one a circular.
FILES: dict[str, str] = {
    # 2015-10-19: Circular: Registrars – Implementation of E-Dividend ...
    "5241b174e109cf3df02ca75353f63ef0651b71f1d9f55115716930a6fd51270b": "circular",
    # 2015-12-31: Circular_Commencement of Direct Cash Settlement (DCS)
    "593879cac0b39f0e482eb01ffcaa8e5f43458d2781a1d0dd2dbeb6493c3168ef": "circular",
    # 2016-08-17: Circular to All Capital Market Operators on Mandatory ...
    "9cd6ac1e19722e3fd508f0b0b435b97035889bc87a9c6d4c862619ea8a67b645": "circular",
    # 2017-07-27: SEC Circular to all Capital Market Operators on ...
    "518b1f1af687524185d5a2879f3b80d9a48229e10afbaa9dbec6f278c2fa102f": "circular",
    # 2018-10-10: Mandatory Registration Of All Capital Market Operators ...
    "b2699b3673ebd4174c63908270bc4793eeed4a02939bd57122e38c8f00b84e6b": "circular",
    # 2019-02-20: Notice To All Issuers And Issuing Houses
    "fb9d2bf3687d7b57f6d433a97cb8f10d0b327526be1bc5d0cdabf414b19f5237": "circular",
    # 2019-03-28: Transfer Of Registration Of Previously Registered ...
    "028feccacc1031a5c454e4db2cdffc193d06da5f915c461d7018e66c09068a34": "circular",
    # 2019-05-27: Unethical Practice Of Commission Sharing By Brokers, ...
    "e60103da75bb2a0cd08171d1527f921ce385e90da2249268857a97a9715d44dd": "circular",
    # 2019-09-13: Reduction Of Exemption Fees For Some Capital Market Experts
    "e308bacbb47704d59c1a09f4b466202de37fd6a97035a98ede83994e225f91b0": "circular",
    # 2019-10-28: Operations Of Nominee Accounts By Capital Market Operators
    "ad8d154bd42aaf0f256be23781035c74b8bd57e6f105d2bf01f4a88fba75445d": "circular",
    # 2020-01-29: Guidelines On Net Capital: SEC Rule 57 And 58
    "fd227e3c23ded19b2dcec4609ba766924b28f57f200aa33909efeb2a1deffcc2": "guideline",
    # 2020-03-13: Maintaining And Updating Comprehensive ...
    "d1ca9fdd44b12a96d9510868a9ba19668b73a536ce13c87f0aaa6eee0a1ec7d8": "circular",
    # 2020-03-23: Circular to all Capital Market Operators/Stakeholders on ...
    "a2119198b78c30df8b8a2effda3b0acc67241516af470613218380da9759f2f7": "circular",
    # 2020-03-26: Clarification On Prohibition Of Gifts At General ...
    "483e426e16b729b4aaaa3a6610bd9e082554fe903b2e9ea84214ce105db54ccc": "circular",
    # 2020-06-18: Requirement For Additional Information On All ...
    "716a0b504df2387005ab64546535164de578314bd4a9cf782f538f7ba5404a8a": "circular",
    # 2020-06-22: New Rules On Collective Investment Schemes
    "e53f9624d69650000ec732d43ccb5f02683eaf4a8815b4eeb5e09347faad6759": "circular",
    # 2020-09-14: Statement On Digital Assets And Their Classification And ...
    "b2413f0a800f74ffae32194f62b3de0e681c90aac83c38175a5832562821d2c1": "circular",
    # 2020-10-22: CIRCULAR TO ALL CAPITAL MARKET OPERATORS
    "fe5c8b0139fd8208507495401a41f3ff9123eb318262aa2b9119ba256661cf86": "circular",
    # 2020-10-22: CIRCULAR – AUDITED ACCOUNTS OF COLLECTIVE INVESTMENT SCHEMES
    "c4ec420a2b6e2cffc03c47f403a700818c3806a35110ab9993a9456cf429f70f": "circular",
    # 2020-12-03: Circular To All Brokers/Dealers
    "18c29004ce487a6304e7dff891b1481e5c017cd813380616acad865156f93acd": "circular",
    # 2021-03-08: Guidance On The Implementation Of Sections 60 – 63_Of ...
    "2d6f3375f76d2f62574784116fe4c0419573ecbfc9d50d519d41b3464116e664": "guideline",
    # 2021-11-08: Guidance On The Implementation Of Sections 60 – 63 Of ...
    "95d9bad43f7b4969ed1a6e933724660187045851e364bd2100ce8e58900035b3": "guideline",
    # 2021-12-16: Circular On The Commencement Of Regulatory Fee On Fixed ...
    "e39879cc3a1d870f38e9572cfdebfc26fa983cccc01f50e6ee4f09846cb01acc": "circular",
    # 2021-12-27: Circular To All Registered Fund/Portfolio Managers On ...
    "b9c738e60bffc2935d37344ec5947ce64e42777381511579c0fc7015a0ea8537": "circular",
    # 2022-01-20: Submission Of Fourth (4th) Quarter Unaudited And Annual ...
    "a87a7c2b19bf416841b53095441dbdbdcf3161eebe4d6226cb5a5521f7f55992": "circular",
    # 2022-03-03: Circular To Issuing Houses On “No-Objection For ...
    "221eab314fc2036d6718e57dc336f42e1150389f8ad78537be5909331fbb6ada": "circular",
    # 2022-04-11: Circular On Processing Fee For Fairness Review Of ...
    "61fd49af3336153172b4d329839330da58884b8aa53b5d736e08dd7e2bea0662": "circular",
    # 2022-09-01: Circular On Periodic Updates Of Registered Farmers ...
    "590ae3a47bca1c760bae92ac33448b924a31c01e15e719a4e12df2d2a666f541": "circular",
    # 2024-03-01: Mandatory Audit Firm Rotation In Public Companies (Joint ...
    "7efac37025863948cfd2618598483b5e5901e1636ba823f8b53589389d21b002": "circular",
    # 2024-06-14: Implementation of Enterprise Risk Management
    "f9dd2f67ca7db1e5b02b12129bac523435c5779d862f463ad6ad9160b69ce33d": "circular",
    # 2024-11-17: Circular To All Public Companies – Publication of ...
    "917626021a68ac734dcec720255004a3309548050ea25b3983480ae991001fb9": "circular",
    # 2024-12-31: Circular to Fund/Portfolio Managers on Payment of ...
    "ce5147cdb2ec77b12ab53981174fd7ea33f3f9812108545b92e08674c006f29e": "circular",
    # 2025-06-03: Circular On The Implementation Of A New Settlement Cycle ...
    "7bf7eb3edb4c4b9a668cd334dd58255b673b4c59fadeb7076ba6b1325ed273c1": "circular",
    # 2025-06-05: Circular To Paying Companies, Capital Market ...
    "840eed810b884456cc1fca76afbb3cbfb642cd0966376350e8683118a918ed88": "circular",
    # 2025-06-19: Circular To All Public Companies And Capital Market ...
    "aefba823b4ecdf9c9487e6e24f93ca55f23957197115e7cabe79ca6a85423db5": "circular",
    # 2025-06-25: Circular On Review And Processing Of Applications For ...
    "e155f793cbd15105c7e9d87c28859a7e74478a9ef0532c21aabf46407d71fb1a": "circular",
    # 2025-07-01: Guidance Note to Capital Market Operators and Public ...
    "1c7acac5ffc18b76e5730d31997d992e7e8c055d0c39a605f9ad4386d9fe1a45": "guideline",
    # 2025-10-02: Interpretative Guidance Note on Private Equity Fund Rules
    "b5f305982be82e54f9ca0a49071dea37888127cc09075522500dc96a7608da13": "guideline",
    # 2026-01-16: Revised Minimum Capital (MC) for Regulated Capital ...
    "9c6e206e0e5bcbfe4ec845e3adaca0d7b32a065c308e9e4c7914c5e2a4af568a": "circular",
    # 2026-05-11: Circular on Mandatory Registration of Collateral ...
    "633ec99aff74d2c0705a160dbf773c28e8dc0f384d79cc2dbdb4e750e230f91f": "circular",
    # 2026-05-15: Transition To T+1 Settlement Cycle In The Nigerian ...
    "05e1118eb533d9b8734ac44a3a8ae8b788ef127537ab6afed65eeae2902d1d33": "circular",
    # 2026-08-12: Clarification On The Implementation Of The T+1 ...
    "0263c0e3fec9dcec7eb5e7af0de70e8d17247d4e01e22f68a3e1a46a8631d198": "circular",
    # 2026-08-14: IMPLEMENTATION OF FATF STATEMENTS ON HIGH-RISK ...
    "6a294d8a678680e6bc224c5fee76bf72afa08a3eac970ceeaa98ac2f2d7f5d81": "circular",
    # 2026-09-23: Implementation Of The IFRS Sustainability Disclosure ...
    "598953ae66f39fe3aa67ac8f461e6a8cc329ddb5961a48da674b191ba5db5e66": "circular",
    # 2018-10-19: Executive Order No. 008 of 2018
    "d0667221acbec281c527eb419ac70a78842d70064e2a93d609fc080a55a8638e": "executive_order",
}


def document_id(kind: str, title: str, date: str) -> str:
    """ng-circular-<title>-<date>: the Commission gives one name to circulars of different days."""
    slug = ng_documents._slug(title)[:80].strip("-") or "untitled"
    if kind == "executive_order":
        return f"ng-{ng_documents._slug(title)[:90]}"  # "Executive Order No. 008 of 2018"
    return f"ng-{kind}-{slug}" + (f"-{date}" if date else "")


def suggested(record: dict, kind: str, title: str) -> tuple[dict, dict]:
    """The details the listing gives, in the record's keys, each with the listing as its evidence."""
    from ingestion import nigeria  # the sources' own descriptions; nigeria never imports this module
    from schema.kinds import record_kind

    listed = record.get("listed") or {}
    publisher = (nigeria.SOURCES.get(record.get("source") or "") or {}).get("publisher") or ""
    values: dict = {
        "expressions": [{"language": "en", "script": "Latn", "direction": "ltr", "this_text": "yes"}],
        "identity.title": title,
        "publication.kind": "official_website",
        "text.form": "official_website",
    }
    known = record_kind(COUNTRY, kind)
    if known:
        family, type_, subtype = known
        values["identity.family"], values["identity.type"] = family, type_
        if subtype:
            values["identity.local_subtype"] = subtype
    if listed.get("date"):
        values["event:published.date"] = listed["date"]
        values["identity.year"] = listed["date"][:4]
    if publisher:
        values["publication.publisher"] = values["publication.name"] = publisher
        values["text.version.label"] = f"As published by {publisher}"
        if kind != "executive_order":  # the President's, whoever's site shows it
            values["issued_by"] = publisher
    if record.get("url"):
        values["publication.url"] = record["url"]
    where = record.get("listing_url") or record.get("url") or record.get("source")
    evidence = {
        key: {"value": value, "page": None, "evidence": f"The publisher's listing ({where})"}
        for key, value in values.items()
    }
    return values, evidence


def document(reading: dict, record: dict) -> dict:
    listed = record.get("listed") or {}
    kind = FILES[record["sha256"]]
    title = " ".join(str(listed.get("title") or "").split())
    values, evidence = suggested(record, kind, title)
    pages = [page["page"] for page in reading["pages"]]
    return {
        "id": document_id(kind, title, listed.get("date") or ""),
        "type": kind,
        "title": title,
        "jurisdiction": COUNTRY,
        "language": "en",
        "url": record.get("url"),
        "media_type": web_files.HTML,
        "pages": [min(pages), max(pages)],
        "listed_title": title,
        "suggested": values,
        "suggested_evidence": evidence,
    }


def prepare(store, items: dict, chosen: list[str], collection, log=print) -> dict:
    """Each chosen page named in FILES, into the collection; one that fails is noted and the rest go on."""
    counts = {"prepared": 0, "documents": 0, "skipped_done": 0, "failed": 0}
    used = {"web": web_files.READER}
    for item_id in chosen:
        record = items[item_id]
        sha = record.get("sha256")
        if sha not in FILES or not str(record.get("stored", "")).endswith(".html"):
            continue
        if collection.done(sha, used):
            counts["skipped_done"] += 1
            continue
        try:
            source_object = f"sources/{COUNTRY}/{record['source']}/{sha}.html"
            reading = web_files.read(store.get(source_object), ".html", record["source"], sha, naira=True)
            sidecar_name = source_object[: -len(".html")] + ".json"
            sidecar = json.loads(store.get(sidecar_name)) if store.exists(sidecar_name) else {}
            made = {
                **document(reading, record),
                "summary": reading["summary"],
                "source_object": source_object,
            }
            provenance = {
                "url": record.get("url"),
                "final_url": sidecar.get("final_url") or record.get("url"),
                "retrieved_at": sidecar.get("retrieved_at") or record.get("last_fetched"),
                "sha256": sha,
                "bytes": sidecar.get("bytes") or record.get("bytes"),
                "media_type": web_files.HTML,
                "source": record["source"],
                "item": item_id,
                "source_object": source_object,
                "listing": record.get("listed"),
                "pages": made["pages"],
            }
            entry = collection.write(made, reading, provenance, sha)
            collection.finish(sha, [entry], source=record["source"], readings=used)
            counts["prepared"] += 1
            counts["documents"] += 1
        except Exception as error:  # noqa: BLE001 - noted and left for a later run
            counts["failed"] += 1
            log(f"failed {item_id}: {type(error).__name__}: {str(error)[:300]}")
    return counts
