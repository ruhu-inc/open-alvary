"""Ghana's approved sources: wave 1 of the survey of 5 December 2026 (private-staging/gh-survey/), which
the owner approved for cataloguing on 2026-12-05 ("continue with Ghana and South Africa"): listings only.
Fetching their files and billed reading wait for a separate approval (ingestion/registry.py enables gh
for "catalogue" alone). Each source records where its listing is, what robots.txt and the site's terms
say (quoted from the survey), and its cadence.

Wave 2 (PURC, the Energy Commission, the Petroleum Commission and NIC): the owner, 2026-12-06, "Yes,
catalogue both": listings only. Fetching their files waits for a separate approval of its own (the wave 1
fetch approval does not cover them).

Wave 3, banking and fintech (the survey of 8 December 2026, docs/research/banking-fintech-2026-12-08/gh-ug.md):
FIC, NPRA and the Collateral Registry as sources, and two single files seeded from the survey (GDPC's Act 931,
the CSA's critical-infrastructure directive). The owner approved cataloguing them on 2026-12-10 ("okay
proceed"): listings only. Their fetch is off and waits for the owner's approval of each kept list. The Data
Protection Commission (dataprotection.org.gh) is left out until the owner decides on its terms."""

TYPES = (
    "act",
    "decree",  # military-era laws: NLCD, NRCD, SMCD, AFRCD, PNDCL
    "constitution",
    "constitutional_instrument",  # C.I.
    "legislative_instrument",  # L.I.
    "executive_instrument",  # E.I.
    "regulation",  # regulations whose listing names no L.I. number
    "rules",
    "practice_direction",
    "directive",
    "guideline",
    "circular",
    "notice",
    "code",
    "order",  # a regulator's order (PURC's regulatory orders)
    "compilation",  # a regulator's volume of several laws (the Bank of Ghana's "Banking & Financial Laws")
)

SOURCES: dict[str, dict] = {
    "parliament-repository": {
        "name": "Parliament of Ghana Institutional Repository: Legal Statutes (Acts, Decrees, C.I., E.I., L.I.)",
        "publisher": "Parliament of Ghana (Parliamentary library)",
        "url": "https://repository.parliament.gh/handle/123456789/282",
        "kinds": [
            "act",
            "decree",
            "constitutional_instrument",
            "legislative_instrument",
            "executive_instrument",
        ],
        "listing": "The repository's DSpace 7 data interface (/server/api/): the sub-communities of LEGAL "
        "STATUTES (core/communities/{uuid}/subcommunities), and each one's items through the title browse "
        "(discover/browses/title/items?scope={uuid}, 100 a request) with their bundles and files embedded: "
        "an item per ORIGINAL file, with its name, size and MD5. The Bills sub-community is left for a "
        "later wave. The search pages (/search) are never used.",
        "robots": "User-agent: * disallows /search, /admin/*, /processes, /submit, /workspaceitems, /profile, "
        "/workflowitems, /entities/*?f; several named crawlers (e.g. WebCopier, Teleport) disallowed "
        "entirely. The REST interface (/server/api/...) and bitstream content are not disallowed.",
        "terms": 'End-user agreement (the DSpace 7 default): content is "for your information and personal use '
        'only"; it forbids copying or republishing "for any commercial purpose whatsoever, without our '
        'express prior written permission". Needs the rights reviewer.',
        "wave": 1,
        "hosts": ["repository.parliament.gh"],
        "file_hosts": ["repository.parliament.gh"],
        "cadence": "weekly",
        "fetch": True,
        "statutes_community": "f7f6e93f-d293-4ce2-b488-707859a3df09",  # handle 123456789/282
    },
    "parliament-acts-list": {
        "name": "Parliament of Ghana website: Acts table (laid, gazetted and assent dates)",
        "publisher": "Parliament of Ghana",
        "url": "https://www.parliament.gh/docs?type=Acts&OT",
        "kinds": ["act"],
        "listing": "The Acts table (one page): Title, Laid by, Laid on, Gazetted on, Date of Assent. Each row "
        "opens its file through the site's showPDF() script, under /epanel/docs/, which robots.txt "
        "disallows: the rows are catalogued for their dates, their files refused and never requested.",
        "robots": "User-agent: * / Disallow: /epanel/ /register9/ /infomax/ /onsite/. The table pages are "
        "allowed, but every document file sits under /epanel/docs/, so the files are disallowed.",
        "terms": '"You may view, copy, download to a local drive, print and distribute the content of this '
        "website, or any part thereof for informational or reference purposes only and for non-commercial "
        'purposes." (disclaimer); footer "© 2026 Parliament of Ghana. All Rights Reserved."',
        "wave": 1,
        "hosts": ["www.parliament.gh"],
        "file_hosts": ["www.parliament.gh"],
        "cadence": "weekly",
        "fetch": True,
    },
    "osp-constitution": {
        "name": "Office of the Special Prosecutor: Constitution PDF",
        "publisher": "Office of the Special Prosecutor (a state body; not the Constitution's publisher)",
        "url": "https://osp.gov.gh/media/Resources/Ghana_Constitution.pdf",
        "kinds": ["constitution"],
        "listing": "No listing page: the one file's address, found by the survey (HEAD 200, application/pdf, "
        "621,718 bytes, last modified 19 April 2025). The catalogue reads only robots.txt and never "
        "requests the file.",
        "robots": "No robots.txt (HTML 404): nothing disallowed.",
        "terms": "Not found (only the file was checked).",
        "wave": 1,
        "hosts": ["osp.gov.gh"],
        "file_hosts": ["osp.gov.gh"],
        "cadence": "monthly",
        "fetch": True,
        "seeds": [
            {
                "url": "https://osp.gov.gh/media/Resources/Ghana_Constitution.pdf",
                "type": "constitution",
                "listed": {
                    "title": "Ghana Constitution",
                    "title_from": "file name",
                    "file_name": "Ghana_Constitution.pdf",
                    "size_bytes": 621718,
                    "last_modified": "2025-04-19",
                    "found_by": "survey of 2026-12-05: HEAD 200, application/pdf, 621,718 bytes, Last-Modified "
                    "Sat, 19 Apr 2025 07:27:38 GMT",
                    "survey_note": "Whether the 1996 amendments are applied is not stated.",
                },
            }
        ],
    },
    "judicial-service": {
        "name": "Judicial Service of Ghana: Supreme Court Rules and practice directions",
        "publisher": "Judicial Service of Ghana",
        "url": "https://judicial.gov.gh/index.php/supreme-court-rules",
        "kinds": ["rules", "practice_direction", "guideline"],
        "listing": "The Supreme Court Rules page (its PDF under /jsfiles/) and the practice directions page "
        "(12 PDFs under /images/practice_directions/, which robots.txt disallows: listed, refused, never "
        "requested).",
        "robots": "Joomla default: disallows /administrator/, /cache/, /cli/, /components/, /images/, /includes/, "
        "/installation/, /language/, /libraries/, /logs/, /media/, /modules/, /plugins/, /templates/, /tmp/. "
        "Practice-direction PDFs are under /images/practice_directions/ (disallowed). /jsfiles/ (Supreme "
        "Court Rules) is allowed.",
        "terms": '"The information provided on this site is protected by copyright laws but can be reproduced '
        'with permission from and acknowledgement to the Judicial Service of Ghana." (home page)',
        "wave": 1,
        "hosts": ["judicial.gov.gh"],
        "file_hosts": ["judicial.gov.gh"],
        "cadence": "weekly",
        "fetch": True,
        "pages": {
            "rules": "https://judicial.gov.gh/index.php/supreme-court-rules",
            "practice_directions": "https://judicial.gov.gh/index.php/e-services/practice-directions",
        },
    },
    "judicial-constitution": {
        "name": "Judicial Service of Ghana: the 1992 Constitution as web pages",
        "publisher": "Judicial Service of Ghana",
        "url": "https://judicial.gov.gh/index.php/preamble",
        "kinds": ["constitution"],
        "listing": "The Constitution menu on the preamble page (the preamble, the schedules and 26 chapter "
        "pages), and each page: an item per page (the page is the text). Links injected into the text "
        "(spam to software shops, hidden by style) are rejected, never kept; the text needs cleaning and a "
        "person's check before use.",
        "robots": "Joomla default (as for the rest of judicial.gov.gh): the /index.php/ pages are allowed.",
        "terms": '"The information provided on this site is protected by copyright laws but can be reproduced '
        'with permission from and acknowledgement to the Judicial Service of Ghana." (home page)',
        "wave": 1,
        "hosts": ["judicial.gov.gh"],
        "file_hosts": ["judicial.gov.gh"],
        "cadence": "monthly",
        "fetch": True,
    },
    "bog": {
        "name": "Bank of Ghana: banking Acts, regulations and directives, notices",
        "publisher": "Bank of Ghana",
        "url": "https://www.bog.gov.gh/supervision-regulation/regulatory-framework/",
        "kinds": [
            "act",
            "compilation",
            "directive",
            "guideline",
            "regulation",
            "legislative_instrument",
            "notice",
        ],
        "listing": "The WordPress REST feeds banking_acts, reg_directives and notice (100 a request, paged by "
        "x-wp-totalpages): title, posting date, record page. The feeds name no file, so each kept entry's "
        "record page is read for its own files (not the listing beside them). Procurement and tender notices, "
        "gold coin prices, reports, FAQs, forms and exposure drafts are left out.",
        "robots": "No robots.txt (nginx 404): nothing disallowed.",
        "terms": '"© 2026 Bank of Ghana. All rights reserved." The disclaimer page has no other text on copying '
        "or reuse.",
        "wave": 1,
        "hosts": ["www.bog.gov.gh"],
        "file_hosts": ["www.bog.gov.gh"],
        "cadence": "weekly",
        "fetch": True,
    },
    "sec": {
        "name": "Securities and Exchange Commission, Ghana: laws, directives and guidelines, circulars and codes",
        "publisher": "Securities and Exchange Commission, Ghana",
        "url": "https://sec.gov.gh/securities-industry-laws/",
        "kinds": [
            "act",
            "legislative_instrument",
            "regulation",
            "directive",
            "guideline",
            "circular",
            "code",
        ],
        "listing": "Three pages: securities industry laws, directives and guidelines, circulars and codes "
        "(sections by heading, tabs by period); each file link with its words.",
        "robots": "WordPress default: only /wp-admin/ disallowed (admin-ajax.php allowed).",
        "terms": '"Copyright © 2026 Securities and Exchange Commission, Ghana. All Rights Reserved" (footer only)',
        "wave": 1,
        "hosts": ["sec.gov.gh"],
        "file_hosts": ["sec.gov.gh", "www.sec.gov.gh"],
        "cadence": "weekly",
        "fetch": True,
        "pages": {
            "laws": "https://sec.gov.gh/securities-industry-laws/",
            "directives and guidelines": "https://sec.gov.gh/directivesandguidelines/",
            "circulars and codes": "https://sec.gov.gh/circularsandcodes/",
        },
    },
    "nca": {
        "name": "National Communications Authority: regulatory framework (Acts, L.I.s, guidelines)",
        "publisher": "National Communications Authority",
        "url": "https://nca.org.gh/regulatory-framework/",
        "kinds": ["act", "legislative_instrument", "regulation", "guideline", "code"],
        "listing": "The regulatory framework page: Legislations, Regulations, and Guidelines, Codes & Others "
        "tabs; each entry's title, description (an Act's long title) and file. ZIP archives and policies are "
        "left out.",
        "robots": "No robots.txt (nginx 404): nothing disallowed.",
        "terms": '"© 2021 National Communications Authority. All Rights Reserved." (footer)',
        "wave": 1,
        "hosts": ["nca.org.gh"],
        "file_hosts": ["nca.org.gh", "www.nca.org.gh"],
        "cadence": "weekly",
        "fetch": True,
    },
    "mincom": {
        "name": "Minerals Commission: Acts and Regulations",
        "publisher": "Minerals Commission",
        "url": "https://www.mincom.gov.gh/acts/",
        "kinds": ["act", "legislative_instrument", "regulation"],
        "listing": "The Acts page (a flip box per Act: title, number, file) and the Regulations page (a title "
        "and file per L.I.; the number and year from the file's name).",
        "robots": "User-agent: * / Disallow: (empty).",
        "terms": '"© 2021 Minerals Commission Ghana . All Rights Reserved" (footer only)',
        "wave": 1,
        "hosts": ["www.mincom.gov.gh"],
        "file_hosts": ["www.mincom.gov.gh", "mincom.gov.gh"],
        "cadence": "weekly",
        "fetch": True,
        "pages": {
            "acts": "https://www.mincom.gov.gh/acts/",
            "regulations": "https://www.mincom.gov.gh/regulations/",
        },
    },
    "purc": {
        "name": "Public Utilities Regulatory Commission: regulatory framework (Acts, L.I.s, orders, guidelines)",
        "publisher": "Public Utilities Regulatory Commission",
        "url": "https://www.purc.com.gh/categ/regulatory-framework/subcategories/legislative-instruments",
        "kinds": ["act", "legislative_instrument", "regulation", "rules", "order", "guideline"],
        "listing": "The regulatory framework pages: Legislative Instruments, Regulatory Orders and Guidelines, "
        "and a page per Act named in their menu (each a list of titled links to /attachment/ files). The "
        "menu's bill and procurement-templates pages are left out; compliance updates on an order, a "
        "utility's response to one, reporting formats and application forms are rejected.",
        "robots": "Disallows /cgi-bin/, /tmp/, /junk/ only.",
        "terms": '"© Copyright PURC (Ghana), All Rights Reserved" (footer only)',
        "wave": 2,
        "hosts": ["www.purc.com.gh"],
        "file_hosts": ["www.purc.com.gh", "purc.com.gh"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-06: "We can start: Ghana's wave 2" (fetch approved)
        "pages": {
            "legislative instruments": "https://www.purc.com.gh/categ/regulatory-framework/subcategories/"
            "legislative-instruments",
            "regulatory orders": "https://www.purc.com.gh/categ/regulatory-framework/subcategories/regulatory-orders",
            "guidelines": "https://www.purc.com.gh/categ/regulatory-framework/subcategories/guidelines",
        },
    },
    "energycom": {
        "name": "Energy Commission: Acts, regulatory instruments, codes and guidelines",
        "publisher": "Energy Commission",
        "url": "https://www.energycom.gov.gh/index.php/regulation/acts",
        "kinds": ["act", "legislative_instrument", "regulation", "rules", "code", "guideline"],
        "listing": "The Regulation menu's pages (Joomla Phoca Download categories): each file box's title, "
        "file name, size and date as listed, and its ?download= link; a category's later pages through its "
        "own page links, and the sub-categories it links. Titles that are slugs ('LIs') give way to the "
        "file's name. Reports, brochures, licence papers and lists are rejected; a file uploaded again "
        "under the same name (on another page) is kept and marked reupload_of the first upload.",
        "robots": "User-agent: * / Allow: /.",
        "terms": '"© 2026 Energy Commission." (footer; its "Terms & Condition" page was not read)',
        "wave": 2,
        "hosts": ["www.energycom.gov.gh"],
        "file_hosts": ["www.energycom.gov.gh", "energycom.gov.gh"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-06: "We can start: Ghana's wave 2" (fetch approved)
        "pages": {
            name: f"https://www.energycom.gov.gh/index.php/regulation/{slug}"
            for name, slug in (
                ("acts", "acts"),
                ("regulatory instruments", "regulatory-instruments"),
                ("codes", "codes-sub-codes"),
                ("energy efficiency instruments", "energy-efficiency-ie"),
                ("electricity instruments", "electricity-transmission-and-distribution"),
                ("renewable energy instruments", "renewable-energy-if"),
                ("natural gas instruments", "natural-gas-ie"),
                ("energy efficiency", "energy-efficiency"),
                ("electricity", "electricity-ie"),
                ("natural gas", "natural-gas"),
                ("local content", "local-content-and-local-participation"),
                ("renewable energy", "renewable-li"),
                ("accredited laboratories", "3rd-party-accredited-laboratories"),
            )
        },
    },
    "petrocom": {
        "name": "Petroleum Commission: Laws & Regulations (Acts, L.I.s, guidelines)",
        "publisher": "Petroleum Commission",
        "url": "https://petrocom.gov.gh/laws-regulations/",
        "kinds": ["act", "decree", "legislative_instrument", "regulation", "guideline"],
        "listing": "The Laws & Regulations page's own record in the WordPress REST interface "
        "(wp/v2/pages?slug=laws-regulations): its Acts, Regulations and Guidelines tabs of Download Manager "
        "packages (title, size as listed, package page, ?wpdmdl= link without its refresh token); and the "
        "media feed (wp/v2/media, PDFs, 100 a request, paged by x-wp-totalpages), whose older uploads of "
        "the same texts are kept and marked: reupload_of the first upload of the same file name, "
        "also_on_laws_page when the page lists the same instrument. Newsletters, outlook reports and "
        "other publications in the media feed are rejected.",
        "robots": "WordPress default: only /wp-admin/ disallowed (www redirects 301 to the bare domain).",
        "terms": '"Copyright © 2026 Petroleum Commission, All rights reserved" (footer only)',
        "wave": 2,
        "hosts": ["petrocom.gov.gh", "www.petrocom.gov.gh"],
        "file_hosts": ["petrocom.gov.gh"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-06: "We can start: Ghana's wave 2" (fetch approved)
    },
    "nic": {
        "name": "National Insurance Commission: Insurance Act 2021, directives, guidelines, circulars, frameworks",
        "publisher": "National Insurance Commission",
        "url": "https://nic.gov.gh/regulation/guidelines",
        "kinds": ["act", "directive", "guideline", "circular"],
        "listing": "The Directives & Guidelines page is built by script from the site's Strapi data interface: "
        "api.nic.gov.gh/api/regulatory-docs (populate=file, 100 a request, paged by its pageCount), read "
        "directly, as the page reads it. Each document's type (Act, Directive, Guideline, Circular, "
        "Framework), title, dates and file. Licence requirements, application, consent and fit-and-proper "
        "forms and the fee schedule are rejected. Files are served through signed links whose token "
        "expires; the address kept is the signed link without its token (a fetch needs a fresh link from "
        "the feed), except the Insurance Act, whose public copy the Insurance Act page links.",
        "robots": "User-agent: * / Allow: / (nic.gov.gh). api.nic.gov.gh: robots.txt read on 2026-12-06, no "
        "rules. nicsws.blob.core.windows.net (the Act's file): robots.txt answers HTTP 400 (no restrictions).",
        "terms": "Disclaimer: \"Where there is any conflict, the Commission's official records and published "
        'documents prevail." (general information only; no reuse terms); footer "© 2026 National '
        'Insurance Commission. All rights reserved."',
        "wave": 2,
        "hosts": ["nic.gov.gh", "api.nic.gov.gh"],
        "file_hosts": ["api.nic.gov.gh", "nicsws.blob.core.windows.net"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-06: wave 2 fetch approved; the fetch renews each signed link
        "pages": {"insurance act": "https://nic.gov.gh/regulation/insurance-act"},
    },
    # Wave 3, banking and fintech. Owner, 2026-12-10: "okay proceed" (catalogue the listings only); fetch
    # waits for the owner's approval of each kept list.
    "fic": {
        "name": "Financial Intelligence Centre: relevant laws (AML/CFT Acts, regulations, instruments)",
        "publisher": "Financial Intelligence Centre, Ghana",
        "url": "https://fic.gov.gh/relevant-laws.html",
        "kinds": ["act", "legislative_instrument", "executive_instrument", "regulation", "guideline"],
        "listing": "One static page, relevant-laws.html: a card per document (its heading, a line on it for "
        "some, and a link to its file under /assets/publications/). Typology reports, risk assessments and "
        "the national AML/CFT policy on the same page are rejected; the reports on other pages are not read.",
        "robots": "No robots.txt (HTTP 404): nothing disallowed.",
        "terms": '"© 2026 Financial Intelligence Centre, Ghana. All Rights Reserved." (footer only)',
        "wave": 3,
        "hosts": ["fic.gov.gh"],
        "file_hosts": ["fic.gov.gh"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
    },
    "npra": {
        "name": "National Pensions Regulatory Authority: the Acts, regulations and guidelines",
        "publisher": "National Pensions Regulatory Authority",
        "url": "https://npra.gov.gh/regulations/act/",
        "kinds": ["act", "legislative_instrument", "regulation", "directive", "guideline"],
        "listing": "Three pages: Act and Regulations (a table of files each), and Guidelines (10 entries a "
        "page, paged by ?start=N), whose entries each have a page of their own with the file. The files are "
        "on npra-live.s3.amazonaws.com. Annual reports are left out.",
        "robots": "No robots.txt (the CMS answers HTTP 404 with its HTML page): nothing disallowed.",
        "terms": 'The "Terms & Conditions" page is a placeholder ("This is terms and conditions page"); footer '
        '"All rights reserved".',
        "wave": 3,
        "hosts": ["npra.gov.gh"],
        "file_hosts": ["npra-live.s3.amazonaws.com"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
        "pages": {
            "act": "https://npra.gov.gh/regulations/act/",
            "regulations": "https://npra.gov.gh/regulations/regulations/",
            "guidelines": "https://npra.gov.gh/regulations/guidelines/",
        },
    },
    "collateral-registry": {
        "name": "Collateral Registry (Bank of Ghana): the Borrowers and Lenders Act, its rules, notices and "
        "directives",
        "publisher": "Collateral Registry, Bank of Ghana",
        "url": "https://www.collateralregistry.gov.gh/",
        "kinds": ["act", "rules", "directive", "notice"],
        "listing": "The home page: every link to a file under /crghomefinal/docs/ (its menu, news slides and "
        "Useful Resources list), with the link's words, or the slide's heading where the link says only "
        "'Read More'. User manuals, FAQs, the returns template and the quarterly reports are rejected. The "
        "bare host has no DNS; www. is used.",
        "robots": "No robots.txt (HTTP 404): nothing disallowed.",
        "terms": '"© 2026 Collateral Registry - All right reserved." (footer)',
        "wave": 3,
        "hosts": ["www.collateralregistry.gov.gh"],
        "file_hosts": ["www.collateralregistry.gov.gh"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
    },
    "gdpc": {
        "name": "Ghana Deposit Protection Corporation: the Ghana Deposit Protection Act, 2016 (Act 931), one file",
        "publisher": "Ghana Deposit Protection Corporation",
        "url": "https://www.gdpc.gov.gh/site/statutes/ghana-deposit-protection-act",
        "kinds": ["act"],
        "listing": "No listing read: the one file the survey found on the statute page (HEAD 200, "
        "application/pdf, 1,651,165 bytes). The catalogue reads only robots.txt and never requests the "
        "file. Act 968 (held from the Parliament repository) and the two compilations on the same pages "
        "are not taken.",
        "robots": "No robots.txt (HTTP 404): nothing disallowed.",
        "terms": '"Copyright © 2026 Ghana Deposit Protection Corporation. All Rights Reserved." (footer only)',
        "wave": 3,
        "hosts": ["www.gdpc.gov.gh"],
        "file_hosts": ["www.gdpc.gov.gh"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
        "seeds": [
            {
                "url": "https://www.gdpc.gov.gh/site/img/2021-05-17-144830GHANA_DEPOSIT_PROTECTION_ACT_2016_ACT_931.pdf",
                "type": "act",
                "listed": {
                    "title": "Ghana Deposit Protection Act, 2016 (Act 931)",
                    "title_from": "survey (the statute page's file)",
                    "number": "Act 931",
                    "year": 2016,
                    "file_name": "2021-05-17-144830GHANA_DEPOSIT_PROTECTION_ACT_2016_ACT_931.pdf",
                    "size_bytes": 1651165,
                    "last_modified": "2026-11-16",
                    "found_by": "survey of 2026-12-08: HEAD 200, application/pdf, 1,651,165 bytes, Last-Modified "
                    "Mon, 16 Nov 2026 11:55:20 GMT",
                    "record_page": "https://www.gdpc.gov.gh/site/statutes/ghana-deposit-protection-act",
                },
            }
        ],
    },
    "csa": {
        "name": "Cyber Security Authority: Directive for the Protection of Critical Information Infrastructure, "
        "one file",
        "publisher": "Cyber Security Authority",
        "url": "https://www.csa.gov.gh/resources.php",
        "kinds": ["directive"],
        "listing": "No listing read: the one file the survey found on the resources page (HEAD 200, "
        "application/pdf, 3,289,104 bytes). The catalogue reads only robots.txt and never requests the "
        "file. The page's other files are Acts already held, policies, reports and a draft bill.",
        "robots": "No robots.txt (HTTP 404): nothing disallowed.",
        "terms": 'Footer only: "All Rights Reserved".',
        "wave": 3,
        "hosts": ["www.csa.gov.gh"],
        "file_hosts": ["www.csa.gov.gh"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
        "seeds": [
            {
                "url": "https://www.csa.gov.gh/resources/Directive_CII.pdf",
                "type": "directive",
                "listed": {
                    "title": "Directive for the Protection of Critical Information Infrastructure",
                    "title_from": "survey (the resources page's file)",
                    "year": 2021,
                    "file_name": "Directive_CII.pdf",
                    "size_bytes": 3289104,
                    "last_modified": "2021-10-04",
                    "found_by": "survey of 2026-12-08: HEAD 200, application/pdf, 3,289,104 bytes, Last-Modified "
                    "Mon, 04 Oct 2021 08:55:05 GMT",
                    "record_page": "https://www.csa.gov.gh/resources.php",
                },
            }
        ],
    },
}


HTML_SOURCES = frozenset({"judicial-constitution"})  # their items are web pages, not files
