"""South Africa: the official sources we catalogue (wave 1), and how each one's listing is read.

    python -m ingestion.countries.za catalogue all          # every source due: listings only, politely
    python -m ingestion.countries.za catalogue govza-acts   # one source
    python -m ingestion.countries.za reparse all            # the kept answers read again, no network
    python -m ingestion.countries.za status

The sources are wave 1 of the survey of 5 December 2026 (private-staging/za-survey/): the Constitution
(DOJ&CD's eleven official-language texts; gov.za's 1996 text and amendment Acts), gov.za's Acts list
(1910-2026, metadata for all; the fetch work list chooses years later), gov.za's national regulations
2020-2026 from its notices list, and Parliament's Acts list as the completeness check beside gov.za.
Owner, 2026-12-05: catalogue these listings only. Fetching files and billed reading wait for the
owner's separate approval (ingestion/registry.py enables only "catalogue" for za).

Wave 2 (the Reserve Bank, 2026-12-08) and wave 3 (the Financial Intelligence Centre and the National
Credit Regulator, banking and fintech survey of 2026-12-08, owner 2026-12-10) are catalogued with
fetch off: their readers are in .sarb and .regulators.

Rights are not settled here: gov.za, Parliament and DOJ&CD allow reuse only for non-commercial
purposes in their site terms (quoted below), while the Copyright Act 98 of 1978, s.12(8)(a), excludes
official texts from copyright. The rights review is pending.
"""

import os
from pathlib import Path

from ingestion import catalogue_engine

from . import govza, justice, parliament, regulators, sarb

TYPES = (
    "constitution",
    "constitutional_amendment",
    "act",
    "regulation",
    "rules",
    "proclamation",
    "notice",
    "directive",  # the Prudential Authority's directives (sarb)
    "guideline",  # its guidance notes and notices, and communications
    "circular",  # its circulars and the Reserve Bank's exchange control circulars
)

GOVZA_ROBOTS = (
    "User-agent: * ... Disallow: /core/ ... /profiles/ ... /admin/ ... /comment/reply/ ... /filter/tips ... "
    "/node/add/ ... /search/ ... /user/register ... /user/password ... /user/login ... /user/logout ... "
    "/media/oembed (and their /index.php/ forms). /documents/ and /sites/default/files/ are not disallowed."
)
GOVZA_TERMS = (
    '"Users may view, copy, download to a local drive, print and distribute the content of this website, '
    "or any part thereof only for non-commercial informational or reference purposes. Users who wish to use "
    "content from this site for commercial purposes may only do so with the prior written permission "
    'obtained from the web manager …" (https://www.gov.za/terms-and-conditions-use-0, read 2026-12-05; '
    "framing is prohibited without GCIS approval). Non-commercial only: the rights review is pending."
)

SOURCES: dict[str, dict] = {
    "dojcd-constitution": {
        "name": "Department of Justice and Constitutional Development: the Constitution in 11 languages",
        "publisher": "Department of Justice and Constitutional Development (DOJ&CD)",
        "url": justice.PDF_PAGE,
        "kinds": ["constitution"],
        "listing": "The static Translations page (constitution/pdf.html): one PDF per official written "
        "language (2026 thirtieth-anniversary edition, as amended), and the English text by chapter (kept "
        "beside the English file, not fetched); the index page (constitution/index.html) for the signing, "
        "promulgation and commencement dates.",
        "robots": "User-agent: * / Disallow: /admin/ /login/ /cart/ /checkout/ /search/ /cgi-bin/ / "
        "Allow: / (https://www.justice.gov.za/robots.txt). The constitution pages and files are allowed.",
        "terms": '"Users may view, copy, download to a local drive, print and distribute the content of this '
        'website, or any part thereof only for non-commercial informational or reference purposes." '
        "(https://www.justice.gov.za/about_web/terms_conditions.htm; commercial use needs prior written "
        'permission. Constitution site footer: "Copyright © The Department of Justice and Constitutional '
        'Development. All Rights Reserved.") Non-commercial only: the rights review is pending, as is '
        'whether the ten translations are "official translations" (s.12(8)(a)).',
        "wave": 1,
        "hosts": ["www.justice.gov.za"],
        "file_hosts": ["www.justice.gov.za"],
        "cadence": "monthly",
        "fetch": True,
    },
    "govza-constitution": {
        "name": "gov.za: the Constitution (1996 text) and the Constitution amendment Acts",
        "publisher": "Government Communication and Information System (GCIS) for the Government of South Africa",
        "url": govza.CONSTITUTION,
        "kinds": ["constitution", "constitutional_amendment"],
        "listing": "The Constitution page (the 1996 text's printable file; the 1993 and 1983 constitutions' "
        "record pages) and the amendments list (/documents/constitution-amendments?page=N, 3 pages of 10), "
        "each amendment's record page for its file where the ledger lacks it. A misfiled notice on the "
        "amendments list is rejected; the page's broken link to the Constitution in all languages is "
        "rejected as off the hosts.",
        "robots": GOVZA_ROBOTS,
        "terms": GOVZA_TERMS,
        "wave": 1,
        "hosts": ["www.gov.za"],
        "file_hosts": ["www.gov.za"],
        "cadence": "monthly",
        "fetch": True,
    },
    "parliament-acts": {
        "name": "Parliament of the Republic of South Africa: Acts (1994-2026)",
        "publisher": "Parliament of the Republic of South Africa",
        "url": "https://www.parliament.gov.za/acts",
        "kinds": ["act"],
        "listing": "The Acts page's JSON feed (/actsjson) in one request with a large perPage: name, number, "
        "year, language, an unlabelled date and the file path (/storage/app/media/Acts/{year}/…pdf). The "
        "completeness check beside gov.za; file sizes unknown (HEAD answered HTTP 500 in the survey).",
        "robots": "User-agent: * / Disallow: /searchresults / Disallow: /searchresults* "
        "(https://www.parliament.gov.za/robots.txt). The feed and the files are allowed.",
        "terms": '"Users may view, copy, download to a local drive, print and distribute the content of this '
        "website, or any part thereof for informational or reference purposes only and for non-commercial "
        'purposes." (https://www.parliament.gov.za/disclaimer). Non-commercial only: the rights review is '
        "pending.",
        "wave": 1,
        "hosts": ["www.parliament.gov.za"],
        "file_hosts": ["www.parliament.gov.za"],
        "cadence": "weekly",
        "fetch": True,
    },
    "govza-acts": {
        "name": "gov.za: Acts (1910-2026)",
        "publisher": "Government Communication and Information System (GCIS) for the Government of South Africa",
        "url": govza.ACTS,
        "kinds": ["act", "constitution", "constitutional_amendment"],
        "listing": "Every page of the Acts list (/documents/acts?page=N, 30 rows a page): title with the "
        "language pair, Act number and year, Gazette number, notice (GoN) number, file size and date. The "
        "rows carry no file link, so each row's record page is read for its file (and commencement, long-"
        "title summary, amendments) unless the ledger already holds it for the same row. All listing "
        "pages are read first; then at most govza.RECORD_PAGES_PER_RUN record pages a run, newest first, "
        "the other rows recorded from the listing alone until a later run reads theirs.",
        "robots": GOVZA_ROBOTS,
        "terms": GOVZA_TERMS,
        "wave": 1,
        "hosts": ["www.gov.za"],
        "file_hosts": ["www.gov.za"],
        "cadence": "weekly",
        "fetch": True,
    },
    "govza-notices": {
        "name": "gov.za: national regulations 2020-2026 (from the notices list)",
        "publisher": "Government Communication and Information System (GCIS) for the Government of South Africa",
        "url": govza.NOTICES,
        "kinds": ["regulation", "rules", "proclamation", "notice"],
        "listing": "The notices list (/documents/notices?page=N, newest first, 30 rows a page) from page 0 to "
        "the first page whose entries are all dated before 2020-01-01; older pages are left by design. Each "
        "row is typed (regulation: the title or a Regulation Gazette number; rules; proclamation; notice) "
        "with its parent Act where the title names it. Regulations and rules (wave 1) have their record "
        "pages read for the file (at most govza.RECORD_PAGES_PER_RUN a run, newest first); proclamations and "
        "other notices are recorded without files; drafts and calls for comment are rejected (the owner's "
        "scope decision is pending). Seeds (govza.NOTICE_SEEDS): base texts before 2020 whose amendments "
        "the list holds, and notices a bank or fintech needs.",
        "robots": GOVZA_ROBOTS,
        "terms": GOVZA_TERMS + ' The notices page adds: "The Government Gazette is published on the '
        "Government Printing Works' website.\"",
        "wave": 1,
        "hosts": ["www.gov.za"],
        "file_hosts": ["www.gov.za"],
        "cadence": "weekly",
        "fetch": True,
    },
    # Owner, 2026-12-08: "add CBN to the list of sources and including Central Banks from other countries".
    # Catalogued (listings only). Fetching waits for the owner: the Reserve Bank's disclaimer forbids
    # copying without its written consent, while s.12(8)(a) of the Copyright Act 98 of 1978 excludes
    # official texts of an administrative nature from copyright (the rights review decides).
    "sarb": {
        "name": "South African Reserve Bank and Prudential Authority: directives, guidance notes, circulars, "
        "standards, exchange control circulars",
        "publisher": "South African Reserve Bank (Prudential Authority)",
        "url": "https://www.resbank.co.za/en/home/publications/directives/banks-directives",
        "kinds": ["act", "regulation", "directive", "guideline", "circular"],
        "listing": "The site's publication search (/bin/sarb/solr/searchForPublication, 100 a request), one "
        "tag a list (sarb.LISTS: the Prudential Authority's directives, guidance notes, circulars, "
        "regulations and standards, and the exchange control circulars); each kept record's detail page is "
        "read for its files under /content/dam/sarb/. Market data, reports, presentations, MOUs, "
        "consultations and drafts are left out.",
        "robots": "User-agent: * / Disallow: /content/dam/ / Allow: /content/dam/sarb/*.pdf, *.doc*, *.xls*, "
        "*.csv, *.txt, *.zip. Pages and /bin/ allowed.",
        "terms": '"All intellectual property rights, including but not limited to copyright and trademarks in '
        "the material contained on this website is held by the South African Reserve Bank and may not be "
        "copied, reproduced, adapted, published or distributed in any form whatsoever without the prior "
        'written consent of the South African Reserve Bank." (/en/home/quick-links/disclaimer, read '
        "2026-12-08)",
        "wave": 2,
        "hosts": ["www.resbank.co.za"],
        "file_hosts": ["www.resbank.co.za"],
        "cadence": "weekly",
        "fetch": False,
    },
    # Owner, 2026-12-10 ("okay proceed"): the banking and fintech sites with no terms issue added as sources
    # and catalogued (listing pages only). Fetching waits for the owner's approval of each kept list
    # (docs/review-lists/za-banking-titles-2026-12-10.csv).
    "fic": {
        "name": "Financial Intelligence Centre: directives, guidance notes, public compliance communications, "
        "the FIC Act and the Money Laundering and Terrorist Financing Control Regulations",
        "publisher": "Financial Intelligence Centre (FIC)",
        "url": "https://www.fic.gov.za/compliance/compliance-guidance/directives/",
        "kinds": ["act", "regulation", "directive", "guideline"],
        "listing": "The site's document feed (/wp-json/wp/v2/dlp_document, 100 a request, paged), one "
        "category a list: 98 directives, 99 guidance notes, 97 public compliance communications (PCCs): "
        "each entry's title, posting date, own page and file address with its rounded size. The About page "
        "for the laws it links (the FIC Act, the MLTFC Regulations consolidated, POCDATARA). Drafts are "
        "left out; sanctions, general notices, media releases, tenders, reports and the archive are other "
        "categories, never asked for.",
        "robots": "User-agent: * / Disallow: /wp-admin/ / Allow: /wp-admin/admin-ajax.php; sitemap "
        "/wp-sitemap.xml (https://www.fic.gov.za/robots.txt). The feed, pages and files are allowed.",
        "terms": '"The information may be used provided that the source is acknowledged where information is '
        'for authorised use." (https://www.fic.gov.za/terms-and-conditions/, read 2026-12-08, banking and '
        "fintech survey)",
        "wave": 3,
        "hosts": ["www.fic.gov.za"],
        "file_hosts": ["www.fic.gov.za"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
    },
    "ncr": {
        "name": "National Credit Regulator: the National Credit Act and its regulations, guidelines and "
        "circulars",
        "publisher": "National Credit Regulator (NCR)",
        "url": "https://www.ncr.org.za/index.php/publications/guidelines",
        "kinds": ["act", "regulation", "guideline", "circular"],
        "listing": "Plain HTML pages: the Act page (/index.php/act/download-the-act: the Act, its amendment "
        "Acts and regulations), the guidelines table, the circulars table (date and title a row) and the "
        "legislation page (regulations; its PAIA manual and forms left out): each file link with its "
        "title. Drafts, proposals and calls for comment (with their annexures) are left out. Whether "
        "circulars are in scope waits for the owner. Public notices (adverts) are not read.",
        "robots": "User-agent: * / Allow: / (https://www.ncr.org.za/robots.txt); the sitemap lists only the "
        "home page.",
        "terms": 'Footer only: "Copyright @ 2014 National Credit Regulator. All Rights Reserved." The '
        "disclaimer page (/index.php/disclainer) has no copying clause (banking and fintech survey, "
        "2026-12-08).",
        "wave": 3,
        "hosts": ["www.ncr.org.za"],
        "file_hosts": ["www.ncr.org.za"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
    },
}

READERS = {
    "dojcd-constitution": justice.read_constitution,
    "govza-constitution": govza.read_constitution,
    "govza-acts": govza.read_acts,
    "govza-notices": govza.read_notices,
    "parliament-acts": parliament.read_acts,
    "sarb": sarb.read_sarb,
    "fic": regulators.read_fic,
    "ncr": regulators.read_ncr,
}

COUNTRY = catalogue_engine.Country(
    code="za",
    staging=Path(os.environ.get("ALVARY_ZA_STAGING", "private-staging/za")),
    sources=SOURCES,
    readers=READERS,
    types=TYPES,
    # The owner's review of the banking and fintech titles (2026-12-10): drops and unsure titles are
    # never fetched; the kept titles are.
    left_out=(Path(__file__).resolve().parents[2] / "catalogue" / "za-left-out-2026-12-10.csv",),
)
