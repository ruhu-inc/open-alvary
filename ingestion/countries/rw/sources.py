"""Rwanda's regulators' sources, read by the shared engine (ingestion.countries.rw). Each records where
its listing is, what robots.txt and the site's terms say, and its cadence."""

TYPES = (
    "law",
    "organic_law",
    "regulation",
    "directive",
    "guideline",  # also guidance notes and frameworks
    "instructions",
)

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

SOURCES: dict[str, dict] = {
    # Owner, 2026-12-08: "Hold lifted; add CBN to the list of sources and including Central Banks from
    # other countries".
    "bnr": {
        "name": "National Bank of Rwanda: laws, regulations, directives and guidelines",
        "publisher": "National Bank of Rwanda (Banki Nkuru y'u Rwanda)",
        "url": "https://www.bnr.rw/lawsandregulations",
        "kinds": list(TYPES),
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
}
