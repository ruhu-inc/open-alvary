"""Rwanda's regulators' sources, read by the shared engine (ingestion.countries.rw). Each records where
its listing is, what robots.txt and the site's terms say, and its cadence."""

TYPES = (
    "law",
    "organic_law",
    "regulation",
    "directive",
    "guideline",  # also guidance notes, frameworks and a regulator's codes of conduct
    "instructions",
    "presidential_order",  # the Capital Market Authority's orders list
    "prime_ministers_order",
    "ministerial_order",
    "order",  # an order whose title does not say whose
)

# The National Bank's own kinds, as first catalogued (2026-12-08).
BNR_DOC_KINDS = ("law", "organic_law", "regulation", "directive", "guideline", "instructions")

# The National Bank's "Laws and Regulations" pages are built in the browser from open JSON lists on
# www.bnr.rw itself, one a sector (read 2026-12-08). The "Law Governing BNR" page has no list of its
# own (its address answers 404): the law is in the Official Gazette, which ingestion.rwanda catalogues.
BNR_LISTS = {
    "banking_laws": "Banking",
    "microfinance_laws": "Microfinance Institutions",
    "ndfis_laws": "Non Deposit Taking Financial Services Providers",
    "insurance_all": "Insurance",
    "pension_all": "Pension",
    "psystem_laws": "Payment System",
    "aml_laws": "AML/CFT",
    "forex_laws": "Foreign Exchange",
    "fm_laws": "Financial Markets",
    "fscp_laws": "Financial Service Consumer Protection",
    "deposit_laws": "Deposit Guarantee Fund",
    "crs_laws": "Credit Reporting System",
    "ccy_laws": "Currency",
    "ccrf_laws": "Cross-cutting",
    "tcsps_laws": "Trust and company service providers",
    "accredlaw": "Accreditations",
    "regulatory_digest_laws": "Regulatory Digest and Market Consultation",
    "regulatoryframeworks": "Regulatory frameworks",
}

# The Capital Market Authority's Regulatory Framework pages (read 2026-12-10), and the kind each lists.
CMA_LISTS = {
    "laws": "law",
    "orders": "order",
    "regulations": "regulation",
    "guidelines": "guideline",
    "directives": "directive",
    "eac-directives": "directive",  # East African Community directives: left out, see cma's listing
}

# The Financial Intelligence Centre's file list folders read (the end of each folder's path), and the
# kind a file there is when its name does not say.
FIC_FOLDERS = {"Guidelines": "guideline", "Regulations_and_Directives": "guideline"}

SOURCES: dict[str, dict] = {
    # Owner, 2026-12-08: "Hold lifted; add CBN to the list of sources and including Central Banks from
    # other countries".
    "bnr": {
        "name": "National Bank of Rwanda: laws, regulations, directives and guidelines",
        "publisher": "National Bank of Rwanda (Banki Nkuru y'u Rwanda)",
        "url": "https://www.bnr.rw/lawsandregulations",
        "kinds": list(BNR_DOC_KINDS),
        "listing": "The JSON lists the site's Laws and Regulations pages read (www.bnr.rw/<list>, one a sector: "
        "sources.BNR_LISTS): each entry's name, file under /documents/, summary, type (laws, regulations, "
        "directives, guidelines) and date last modified. A file listed under several sectors is one item. "
        "Risk assessments, evaluation reports, digests, the privacy policy and the procurement rules are "
        "left out.",
        "robots": "User-agent: * / Disallow: (empty): nothing disallowed.",
        "terms": '"Copyright © NBR <year> All Rights Reserved." (footer). The Terms of Use for Official '
        'Statistics cover statistics only; for other content they name "the NBR logo and photographs" '
        "as needing permission.",
        "wave": 1,
        "hosts": ["www.bnr.rw"],
        "file_hosts": ["www.bnr.rw"],
        "cadence": "monthly",
        "fetch": True,
        "lists": BNR_LISTS,
    },
    # Owner, 2026-12-10: "okay proceed" to adding the banking and fintech sites with no terms issue
    # (survey docs/research/banking-fintech-2026-12-08/rw.md) and cataloguing them, listing pages only.
    # Fetching waits for the owner's approval of the kept list.
    "cma": {
        "name": "Capital Market Authority: laws, orders, regulations, guidelines and directives",
        "publisher": "Capital Market Authority (Rwanda)",
        "url": "https://www.cma.rw/regulatory-framework",
        "kinds": ["law", "presidential_order", "prime_ministers_order", "ministerial_order", "order"]
        + ["regulation", "directive", "guideline"],
        "listing": "The Regulatory Framework's pages, one a type (www.cma.rw/regulatory-framework/<list>: "
        "sources.CMA_LISTS), each a list of cards with the title, the date (month first) and the size, "
        "its further pages followed by the Next link as the site renders it. The EAC directives page is "
        "read and its entries left out (regional instruments: the owner's decision); Process & "
        "Procedures is not read.",
        "robots": "robots.txt answers 404 (a web page): nothing is disallowed (survey 2026-12-08; read "
        "again 2026-12-10).",
        "terms": 'A disclaimer page only, on accuracy and liability, with no copying terms. Footer: "Capital '
        'Markets Authority (CMA). Copyright © 2026".',
        "wave": 1,
        "hosts": ["www.cma.rw"],
        "file_hosts": ["www.cma.rw"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
        "lists": CMA_LISTS,
    },
    "fic": {
        "name": "Financial Intelligence Centre: guidelines, regulations and directives",
        "publisher": "Financial Intelligence Centre (Rwanda)",
        "url": "https://www.fic.gov.rw/publications",
        "kinds": ["regulation", "directive", "guideline", "instructions"],
        "listing": "The Publications page's TYPO3 file list: only the folders sources.FIC_FOLDERS (Guidelines; "
        "Regulations and Directives), their addresses and further pages followed as the site renders "
        "them (signed with a cHash, never built). Each file's name, size and date modified as shown; the "
        "file name is the title. Laws and Orders (held from the Gazette and the Law Reform Commission), "
        "the AML/CFT policy, international instruments and reports are not read.",
        "robots": "The * rules disallow only ?id=, &id=, L=0, type=98, /typo3temp/, /*/Private/, "
        "/*/Configuration/, *.sql and /wp-admin/; a long blocklist names other bots, not ours. The file "
        "list addresses used are allowed (survey 2026-12-08; read again 2026-12-10).",
        "terms": 'No terms page found. Footer: "© 2026 Financial Intelligence Centre". A reCAPTCHA script '
        "is on the page; no challenge was served.",
        "wave": 1,
        "hosts": ["www.fic.gov.rw"],
        "file_hosts": ["www.fic.gov.rw"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
        "folders": FIC_FOLDERS,
    },
}
