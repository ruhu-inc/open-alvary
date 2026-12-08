"""Uganda's approved sources: wave 1 of the survey of 6 December 2026 (private-staging/ug-survey/), which
the owner approved for cataloguing and fetching on 2026-12-06 ("Uganda's wave 1"; ingestion/registry.py
enables ug for "catalogue" and "fetch"). Wave 1 is the survey's recommended first steps that need no
login, no permission and no subscription: Parliament's Acts pages (2000-2024) and the Bill Tracker's
assented Acts (2025-2026), ULRC's free Constitution and the open metadata of its 7th Revised Edition
(recorded without files: the texts are behind a subscription and are never fetched), the Judiciary's
rules, practice directions and circulars, and the open regulators (Bank of Uganda, CMA, NEMA, PPDA,
URSB, UCC, PDPO). Each source records where its listing is, what robots.txt and the site's terms say
(quoted from the survey), and its cadence.

Held, with the reason (never catalogued or fetched while held): the UPPC Gazette (its downloads go
through a portal that needs an account) and ERA (its terms allow only personal, non-commercial use).
Left out altogether: ULII, which is not official and whose robots.txt says "ai-input=no" and refuses
ClaudeBot and anthropic-ai."""

TYPES = (
    "act",
    "constitution",
    "constitutional_amendment",  # a Constitution (Amendment) Act
    "statutory_instrument",  # an instrument whose listing gives its S.I. number
    "regulation",  # regulations whose listing names no S.I. number
    "rules",
    "practice_direction",
    "order",
    "directive",
    "regulatory_notice",  # a regulator's numbered notice (the CMA's "Regulatory Notice No. 4 of 2026")
    "guideline",  # also technical standards and frameworks (no closer kind)
    "circular",
)

SOURCES: dict[str, dict] = {
    "parliament-acts": {
        # Its certificate comes without the intermediate a browser fetches itself (from the certificate's
        # own CA Issuers address); the intermediate is pinned, and must chain to a standard root.
        "intermediates": [
            {
                "file": "geotrust-tls-rsa-ca-g1.pem",
                "sha256": "c06e307f7cfc1d32fa72a4c033c87b90019af216f0775d64978a2eca6c8a230e",
            }
        ],
        "name": "Parliament of Uganda: Acts (year pages 2000-2024)",
        "publisher": "Parliament of the Republic of Uganda",
        "url": "https://www.parliament.go.ug/acts",
        "kinds": ["act", "constitutional_amendment"],
        "listing": "The Acts index (two pages: 2024 back to 2005, then 2004-2000) and each year's page under "
        "/acts/: a row per attached file, its name and the size the page prints. Files are served by "
        "cmis.parliament.go.ug (/cmis/views/{uuid}%253B1.0), which asks Crawl-delay: 10.",
        "robots": "Drupal default: disallows /core/, /profiles/, /admin/, /search/, /user/*, /node/add/, "
        "/comment/reply/ and similar. /acts, /bills, /documents and /sites/default/files are allowed. File "
        "host cmis.parliament.go.ug: Drupal 7 default with 'Crawl-delay: 10'; /cmis/views/ is allowed.",
        "terms": '"Parliament of Uganda Copyright. All Rights Reserved." (footer only; no terms page)',
        "tls": "www.parliament.go.ug sends its certificate (GeoTrust TLS RSA CA G1, *.parliament.go.ug) "
        "without the intermediate, so ordinary verification fails ('unable to get local issuer "
        "certificate'). The catalogue does not get around it: the source stops until the chain is "
        "completed with full verification kept on.",
        "wave": 1,
        "hosts": ["www.parliament.go.ug", "parliament.go.ug"],
        "file_hosts": ["cmis.parliament.go.ug"],
        "cadence": "monthly",
        "fetch": True,
    },
    "bill-tracker": {
        "timeout": 180,  # its pages took over 60 seconds on 2026-12-06
        "name": "Parliament of Uganda: Bill Tracker (assented Acts of 2025-2026 and later)",
        "publisher": "Parliament of the Republic of Uganda",
        "url": "https://bills.parliament.ug/",
        "kinds": ["act", "constitutional_amendment"],
        "listing": "The tracker's one table of every bill (bill number, title, type, date tabled, committee, "
        "status, sponsor). Only bills marked assented and tabled from 2024 on are opened (their record "
        "pages, user_bill_stage.php?billid=N): the Act file attached beside the bill is the item, with the "
        "bill's number, object (long title), sponsor and dated stages. The bills themselves, reports and "
        "certificates are left for a later decision; earlier Acts are on Parliament's year pages.",
        "robots": "None: /robots.txt returns HTTP 404 (Webuzo default page). Nothing disallowed.",
        "terms": "None shown: no footer copyright or terms on the tracker.",
        "wave": 1,
        "hosts": ["bills.parliament.ug"],
        "file_hosts": ["bills.parliament.ug"],
        "cadence": "weekly",
        "fetch": True,
        "from_year": 2024,  # bills tabled from this year whose Acts are not on the year pages (to 2024)
    },
    "ulrc-constitution": {
        "name": "Uganda Law Reform Commission: the Constitution of 1995, updated (free)",
        "publisher": "Uganda Law Reform Commission (ULRC)",
        "url": "https://publications.ulrc.go.ug/laws-of-uganda/",
        "kinds": ["constitution"],
        "listing": "The portal's data interface (laws.go.ug/api/constitutions, the Strapi collection its page "
        "reads): the updated English text, marked Free. The translations (Kiswahili and 21 Ugandan "
        "languages) are recorded without files: the listing does not mark any as an official text, and "
        "the survey leaves them to the owner (decision 10).",
        "robots": "publications.ulrc.go.ug: 'User-agent: * / Disallow:' (nothing disallowed). laws.go.ug: the "
        "two blocking lines are commented out (nothing disallowed).",
        "terms": '"Copyright © 2026 Uganda Law Reform Commission. All Rights Reserved." (footer of ulrc.go.ug); '
        "the Terms of Use page is empty. Each item's access is in the data interface ('Free' or 'For "
        "Subscription').",
        "wave": 1,
        "hosts": ["laws.go.ug"],
        "file_hosts": [
            "ulrc-publications.s3.amazonaws.com",
            "ulrc-files-and-folders.s3.eu-central-1.amazonaws.com",
        ],
        "cadence": "monthly",
        "fetch": True,
    },
    "ulrc-revised-edition": {
        "name": "Uganda Law Reform Commission: 7th Revised Edition of the Principal Laws (metadata only)",
        "publisher": "Uganda Law Reform Commission (ULRC)",
        "url": "https://publications.ulrc.go.ug/laws-of-uganda/",
        "kinds": ["act", "constitution"],
        "listing": "The portal's data interface (laws.go.ug/api/laws-of-ugandas, 100 a request, paged by its "
        "pageCount): each revised Act's Cap number, name, long title, thematic title and commencement. "
        "Every Act is 'For Subscription', so each is recorded without a file ('behind a subscription'): "
        "its file address is never requested, even where it answers openly.",
        "robots": "laws.go.ug: the two blocking lines are commented out (nothing disallowed).",
        "terms": '"Copyright © 2026 Uganda Law Reform Commission. All Rights Reserved."; revised Acts "For '
        'Subscription" (Bronze, Platinum, Diamond and Enterprise tiers).',
        "wave": 1,
        "hosts": ["laws.go.ug"],
        "file_hosts": [],
        "cadence": "monthly",
        "fetch": False,  # metadata only: nothing to fetch without a ULRC licence
    },
    "judiciary": {
        "name": "Judiciary of Uganda: rules, practice directions and circulars",
        "publisher": "The Judiciary of the Republic of Uganda",
        "url": "https://www.judiciary.go.ug/data/publications/",
        "kinds": ["rules", "practice_direction", "statutory_instrument", "guideline", "circular", "act"],
        "listing": "The publications index and two of its categories, each paged (10 a page): Statutory "
        "Instruments, Practice Directions and Rules; Circulars. Acts (on Parliament's pages) and the 25 "
        "judgments (wave 2, after a privacy policy) are left out.",
        "robots": "24 lines, all comments (the Cloudflare content-signal preamble) with no User-agent, "
        "Disallow or Content-Signal line: nothing disallowed and no signal set.",
        "terms": '"© 2026 The Judiciary of the Republic of Uganda" (footer only)',
        "wave": 1,
        "hosts": ["www.judiciary.go.ug"],
        "file_hosts": ["www.judiciary.go.ug", "judiciary.go.ug"],
        "cadence": "monthly",
        "fetch": True,
        "categories": {
            "rules": "Statutory Instruments, Practice Directions and Rules",
            "circulars": "Circulars",
        },
    },
    "bou": {
        "name": "Bank of Uganda: Acts, regulations and supervisory circulars",
        "publisher": "Bank of Uganda",
        "url": "https://www.bou.or.ug/",
        "kinds": ["act", "statutory_instrument", "regulation", "rules", "order", "guideline", "circular"],
        "listing": "The site's data interface (bou.or.ug/api/supervision, Strapi, the record its script-built "
        "page reads): Acts and regulations by category, supervisory circulars by year, each with its "
        "file's name, size and address.",
        "robots": "None: /robots.txt returns the app's HTML page. Nothing disallowed.",
        "terms": '"BOU is pleased to allow Users to visit the Site and download and copy the information, '
        'documents and materials (collectively, "Materials") from the Site for User use subject to the '
        'terms and conditions outlined below ..." (Website Usage Agreement)',
        "wave": 1,
        "hosts": ["bou.or.ug", "www.bou.or.ug"],
        "file_hosts": ["bou.or.ug", "www.bou.or.ug"],
        "cadence": "monthly",
        "fetch": True,
    },
    "cma": {
        "name": "Capital Markets Authority: regulations, Acts and guidelines",
        "publisher": "Capital Markets Authority Uganda",
        "url": "https://cmauganda.co.ug/regulations/",
        "kinds": [
            "act",
            "statutory_instrument",
            "regulation",
            "rules",
            "guideline",
            "circular",
            "directive",
            "regulatory_notice",
        ],
        "listing": "The Regulations page (each download link with its title), and the WordPress media feed "
        "(PDFs, 100 a request, paged by x-wp-totalpages) for the Acts and guidelines. Drafts for comment, "
        "reports, notices of meetings and other publications are rejected.",
        "robots": "Yoast: 'User-agent: * / Disallow:' (nothing disallowed); sitemap_index.xml.",
        "terms": '"© 2026 Capital Markets Authority | All Rights Reserved" (footer only)',
        "wave": 1,
        "hosts": ["cmauganda.co.ug", "www.cmauganda.co.ug"],
        "file_hosts": ["cmauganda.co.ug", "www.cmauganda.co.ug"],
        "cadence": "monthly",
        "fetch": True,
    },
    "nema": {
        "name": "National Environment Management Authority: environmental Acts and regulations",
        "publisher": "National Environment Management Authority",
        "url": "https://www.nema.go.ug/en/laws/",
        "kinds": ["act", "statutory_instrument", "regulation", "guideline"],
        "listing": "The Laws page and the Regulations page: each file link with its title (S.I. numbers in "
        "many). Lists, forms and other non-legal files are rejected.",
        "robots": "Drupal 7 default: disallows /includes/, /admin/, /search/, /user/*, /node/add/ and similar. "
        "/en/ and /sites/ files allowed.",
        "terms": '"Copyright © National Environment Management Authority, 2026. All rights reserved!" (footer)',
        "wave": 1,
        "hosts": ["www.nema.go.ug", "nema.go.ug"],
        "file_hosts": ["www.nema.go.ug", "nema.go.ug"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "laws": "https://www.nema.go.ug/en/laws/",
            "regulations": "https://www.nema.go.ug/en/regulations/",
        },
    },
    "ppda": {
        "name": "PPDA: the Act Cap. 205 and procurement regulations",
        "publisher": "Public Procurement and Disposal of Public Assets Authority",
        "url": "https://www.ppda.go.ug/ppda-regulations/",
        "kinds": ["act", "statutory_instrument", "regulation", "guideline", "circular"],
        "listing": "The legal framework page (the Act) and the regulations page: each PDF link with its "
        "words or file name. Procurement notices, plans and reports are rejected.",
        "robots": "WordPress default: disallows /wp-admin/ only.",
        "terms": '"©2026. The Public Procurement and Disposal of Public Assets Authority – All Rights Reserved" '
        "(footer)",
        "wave": 1,
        "hosts": ["www.ppda.go.ug", "ppda.go.ug"],
        "file_hosts": ["www.ppda.go.ug", "ppda.go.ug"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "legal framework": "https://www.ppda.go.ug/legal-framework/",
            "regulations": "https://www.ppda.go.ug/ppda-regulations/",
        },
    },
    "ursb": {
        "name": "Uganda Registration Services Bureau: business registration and IP Acts and regulations",
        "publisher": "Uganda Registration Services Bureau",
        "url": "https://ursb.go.ug/acts-and-regulations-business-registration/",
        "kinds": ["act", "statutory_instrument", "regulation", "rules", "guideline"],
        "listing": "The Acts and regulations pages (business registration, intellectual property, copyright): "
        "each PDF linked or embedded (the embedded viewer's file address), with its words or file name. "
        "Forms, fee schedules that are not regulations, and tribunal cause lists are rejected.",
        "robots": "WordPress default: disallows /wp-admin/ only.",
        "terms": "Not found (no terms or footer copyright line captured by the survey).",
        "wave": 1,
        "hosts": ["ursb.go.ug", "www.ursb.go.ug"],
        "file_hosts": ["ursb.go.ug", "www.ursb.go.ug"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "business registration": "https://ursb.go.ug/acts-and-regulations-business-registration/",
            "intellectual property": "https://ursb.go.ug/intellectual-property-acts-and-regulations/",
            "copyright": "https://ursb.go.ug/acts-and-regulations-copyright-and-neighboring-rights/",
        },
    },
    "ucc": {
        "name": "Uganda Communications Commission: the Act, regulations, standards and frameworks",
        "publisher": "Uganda Communications Commission",
        "url": "https://www.ucc.co.ug/standards-regulations-guidelines-and-frameworks/",
        "kinds": ["act", "statutory_instrument", "regulation", "guideline", "directive"],
        "listing": "The standards, regulations, guidelines and frameworks page and the Regulations 2019 page: "
        "each PDF link with its words or file name. Drafts for consultation, notices and reports are "
        "rejected.",
        "robots": "WordPress default: disallows /wp-admin/ only.",
        "terms": '"© Uganda Communications Commission 2026 - All Rights Reserved" (the footer\'s Terms of Use '
        "link goes nowhere)",
        "wave": 1,
        "hosts": ["www.ucc.co.ug", "ucc.co.ug"],
        "file_hosts": ["www.ucc.co.ug", "ucc.co.ug"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "standards and frameworks": "https://www.ucc.co.ug/standards-regulations-guidelines-and-frameworks/",
            "regulations 2019": "https://www.ucc.co.ug/regulations-2019/",
        },
    },
    "pdpo": {
        "name": "Personal Data Protection Office: the Act, regulations and guidance",
        "publisher": "Personal Data Protection Office (under NITA-U)",
        "url": "https://pdpo.go.ug/knowledge-center",
        "kinds": ["act", "statutory_instrument", "regulation", "guideline", "circular"],
        "listing": "The knowledge centre's entries as its sitemap lists them (the site is script-built): Acts, "
        "regulations and guidance. Decisions on complaints name individuals and wait for a privacy policy "
        "(survey decision 7); forms, notices and press releases are rejected.",
        "robots": "'User-agent: * / Allow: /' with a sitemap.",
        "terms": "None seen (only the page shell and sitemap were read by the survey).",
        "wave": 1,
        "hosts": ["pdpo.go.ug", "api.pdpo.go.ug"],
        # the files' own host: each answers JSON wrapping the PDF in base64, which the fetch job unwraps
        "file_hosts": ["pdpo.go.ug", "api.pdpo.go.ug", "docfy.pdpo.labs.govnet.ug"],
        "cadence": "monthly",
        "fetch": True,
    },
    "uppc-gazette": {
        "name": "UPPC EGazettes: the Uganda Gazette (1912-2026)",
        "publisher": "Uganda Printing and Publishing Corporation",
        "url": "https://uppc.go.ug/index.php/egazettes",
        "kinds": [],
        "listing": "Not read while held.",
        "robots": "Drupal default; /index.php/egazettes and its query filters are not disallowed; /search/ is.",
        "terms": '"Published weekly and open to the public, every issue is available here as a free electronic '
        'copy. ... To download a copy for your records, continue on the UPPC Service Portal." (the portal '
        "needs an account)",
        "wave": 2,
        "hosts": ["uppc.go.ug"],
        "file_hosts": [],
        "cadence": "monthly",
        "fetch": False,
        "held": "downloads go through UPPC's Service Portal, which needs an account; the preview files "
        "answered 403. Not in wave 1: wait for UPPC's answer on automated fetching (survey decision 3).",
    },
    "era": {
        "name": "Electricity Regulatory Authority: Acts, regulations and codes",
        "publisher": "Electricity Regulatory Authority",
        "url": "https://www.era.go.ug/laws/",
        "kinds": [],
        "listing": "Not read while held.",
        "robots": "WordPress default: disallows /wp-admin/ only.",
        "terms": '"Electricity Regulatory Authority authorizes to view and download the information '
        '("Materials") at this Web site ("Site") only for personal, non-commercial use." (Legal Disclaimer)',
        "wave": 2,
        "hosts": ["www.era.go.ug"],
        "file_hosts": [],
        "cadence": "monthly",
        "fetch": False,
        "held": "its terms allow only personal, non-commercial use; wave 2 after the rights review",
    },
}
