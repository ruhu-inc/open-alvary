"""Tanzania's approved sources: waves 1 and 2 of the survey of 6 December 2026 (private-staging/tz-survey/),
which the owner approved for cataloguing and fetching on 2026-12-06 ("We can fetch it but maybe not start
Wave 1 and Wave 2 for OCR and Layout parsed"; ingestion/registry.py enables tz for "catalogue" and
"fetch" only: no reading). Each source records where its listing is, what robots.txt and the site's
terms say (quoted from the survey), and its cadence.

Wave 1: the Office of the Solicitor General's e-Library (DSpace: the Principal Legislation with the
Revised Edition 2023, the Revised Edition's Annual Supplement 2025, the Acts as enacted 2002-2026, the
Government Notices, the Gazette 2019-2024 and the Constitution), the Attorney General's 2026 Gazette and
Constitution, the Chief Parliamentary Draftsman's pages, Parliament's subsidiary legislation and Katiba,
and the Bank of Tanzania, TRA, CMSA, PDPC and FCC. Wave 2: TCRA, EWURA, PURA, TIRA, BRELA, TISEZA and the
Attorney General's Acts (largely the Revised Edition chapters the e-Library already has).

Held, with the reason (never catalogued or fetched while held): the e-Library's judgments and bills
(optional in the survey, not approved), the Judiciary's e-Maktaba (its terms forbid automated extraction
without authorisation), Parliament's POLIS feeds and the Mining Commission (not in the approved waves;
both servers leave out their intermediate certificate) and the drafters' online laws system (no answer).
Left out altogether: TanzLII, which is not official and whose robots.txt says "ai-input=no" and refuses
ClaudeBot and anthropic-ai.

Zanzibar's own laws found on these sites (Katiba ya Zanzibar, the Zanzibar microfinance law on the
Bank of Tanzania's pages) are listed without a file: Zanzibar is noted only (survey; register scope-073).
"""

TYPES = (
    "act",  # an Act as enacted, a Revised Edition chapter ("Cap. 24 R.E. 2023") or its Annual Supplement
    "constitution",
    "ordinance",  # a colonial-era Ordinance not yet revised as a chapter
    "regulation",  # regulations (Kiswahili "Kanuni"), most published as a Government Notice
    "rules",
    "order",  # an order (Kiswahili "Amri")
    "by_law",  # a local authority's by-laws (Kiswahili "Sheria ndogo")
    "notice",  # a Government Notice that is a notice, deed or declaration, not regulations, rules or an order
    "directive",
    "gazette",  # Gazeti la Serikali (the Government Gazette); TRA's EAC Gazette issues
    "guideline",  # also practice notes, procedures, frameworks and codes of conduct
    "circular",  # a regulator's circular (Kiswahili "Waraka")
)

EGA_ROBOTS_OPEN = "User-agent: * / Disallow: (empty): everything allowed."
OSG = "https://elibrary.osg.go.tz"
OSG_ROBOTS = (
    "DSpace default: User-agent: * disallows /search, /admin/*, /processes, /submit, /workspaceitems, "
    "/profile, /workflowitems, /entities/*?f; named misbehaving crawlers disallowed entirely. The REST "
    "interface (/server/api/...) and file content are not disallowed. The search UI is never used."
)
OSG_TERMS = (
    '"Hakimiliki ©2024. Ofisi ya Wakili Mkuu wa Serikali. Haki zote zimehifadhiwa." (the parent site; the '
    "DSpace end-user agreement page answers 404; no reuse terms found)"
)
OSG_LISTING = (
    "The DSpace REST interface: /server/api/discover/browses/title/items scoped to the collection or "
    "community, 20 a request with each item's bundles and files embedded: a ledger item per original "
    "file, with its name, size, MD5 checksum and the size of the text DSpace extracted from it, and the "
    "item's title, alternative title, citation, abstract (the long title for Acts), date issued, author, "
    "publisher, language and subjects. Two files with the same MD5 are one item. The OAI-PMH index is "
    "empty, so REST is the only listing."
)


def _osg(name, scope, kind, version, count, **more):
    return {
        "name": f"Office of the Solicitor General e-Library: {name}",
        "publisher": "Office of the Solicitor General (Ofisi ya Wakili Mkuu wa Serikali)",
        "url": f"{OSG}/server/api/discover/browses/title/items?scope={scope}",
        "kinds": more.pop("kinds", [kind]),
        "listing": OSG_LISTING,
        "robots": OSG_ROBOTS,
        "terms": OSG_TERMS,
        "wave": 1,
        "hosts": ["elibrary.osg.go.tz"],
        "file_hosts": ["elibrary.osg.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "timeout": 180,  # a page of items with their files embedded is slow to come
        "scopes": {scope: name},
        "default_kind": kind,
        "version": version,
        "survey_count": count,
        **more,
    }


SOURCES: dict[str, dict] = {
    # --- wave 1 ------------------------------------------------------------------------------------
    "osg-principal": _osg(
        "Principal Legislation (mostly Revised Edition 2023 chapters)",
        "62657fa2-7c35-4664-bcf1-88a01869d835",
        "act",
        None,  # from each title ("R.E. 2023"); older revisions say theirs
        569,
        kinds=["act", "ordinance"],
    ),
    "osg-revised-supplement-2025": _osg(
        "Revised Edition 2023 (Annual Supplement) 2025",
        "5e30b736-c0cf-4f02-8499-1629d4d839e6",
        "act",
        "R.E. 2023 A.S. 2025",
        74,
    ),
    "osg-act-supplements": _osg(
        "Act Supplements 2002-2026 (Acts as enacted, by year)",
        "7aea1184-52cd-49d1-add6-165a0e840800",
        "act",
        "as enacted",
        251,
        kinds=["act", "ordinance"],
    ),
    "osg-subsidiary": _osg(
        "Subsidiary Legislation (Government Notices)",
        "b3e6b098-dc34-476e-8776-079ce5021798",
        "notice",
        "as made",
        240,
        kinds=["regulation", "rules", "order", "notice", "by_law", "guideline"],
    ),
    "osg-gazette": _osg(
        "Government Gazette (Gazeti la Serikali) 2019-2024",
        "5dabd0c5-5965-4276-9e4b-d7e2809d8756",
        "gazette",
        None,
        267,
    ),
    "osg-constitution": {
        **_osg(
            "the Constitution of the United Republic of Tanzania, 1977 (English and Kiswahili)",
            "3ecd556b-e16a-444b-bcff-3a5b84b13054",
            "constitution",
            None,
            3,
        ),
        "url": f"{OSG}/server/api/core/communities/4a5a7684-df8d-48d3-8a55-514c50fa1f7f/collections",
        "scopes": {
            "3ecd556b-e16a-444b-bcff-3a5b84b13054": "The Constitution of the United Republic of Tanzania Of 1977",
            "e6a63e42-267c-432b-a60c-e5d7cd08924f": "Katiba ya Zanzibar 1984",
        },
    },
    "oag-gazette-2026": {
        "name": "Office of the Attorney General: Government Gazette 2026",
        "publisher": "Office of the Attorney General (Ofisi ya Mwanasheria Mkuu wa Serikali)",
        "url": "https://www.oag.go.tz/documents/government-gazzete",
        "kinds": ["gazette"],
        "listing": "The e-Government (e-GA) CMS page of Gazette issues, 10 a page (?page=N): each issue's file "
        "link with its title and date.",
        "robots": EGA_ROBOTS_OPEN,
        "terms": '"© 2026. OAG - All Rights Reserved." (footer only)',
        "wave": 1,
        "hosts": ["www.oag.go.tz"],
        "file_hosts": ["www.oag.go.tz"],
        "cadence": "weekly",
        "fetch": True,
        "pages": {
            "government gazette": {
                "url": "https://www.oag.go.tz/documents/government-gazzete",
                "kind": "gazette",
            }
        },
    },
    "oag-constitution": {
        "name": "Office of the Attorney General: the Constitution (English)",
        "publisher": "Office of the Attorney General (Ofisi ya Mwanasheria Mkuu wa Serikali)",
        "url": "https://www.oag.go.tz/documents/publications-kisw",
        "kinds": ["constitution"],
        "listing": "The e-GA CMS page 'publications-kisw': the Constitution of the United Republic of Tanzania "
        "(English) and Katiba ya Zanzibar (listed without a file: Zanzibar is noted only).",
        "robots": EGA_ROBOTS_OPEN,
        "terms": '"© 2026. OAG - All Rights Reserved." (footer only)',
        "wave": 1,
        "hosts": ["www.oag.go.tz"],
        "file_hosts": ["www.oag.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "constitution": {
                "url": "https://www.oag.go.tz/documents/publications-kisw",
                "kind": "constitution",
            }
        },
    },
    "ocpd": {
        "name": "Office of the Chief Parliamentary Draftsman: Gazette, Annual Supplement 2025, Acts, regulations",
        "publisher": "Office of the Chief Parliamentary Draftsman (Ofisi ya Mwandishi Mkuu wa Sheria)",
        "url": "https://www.ocpd.go.tz/publications/government-gazette",
        "kinds": ["gazette", "act", "regulation", "rules", "order", "notice"],
        "listing": "The e-GA CMS publication pages, each paged (?page=N): Gazette issues, the Revised "
        "Edition's Annual Supplement 2025 chapters (Kiswahili and English; the chapter number is in the "
        "file's name), Acts and regulations. Bills (none listed) are left out.",
        "robots": EGA_ROBOTS_OPEN,
        "terms": '"Vigezo na Masharti yafuatayo yanasimamia matumizi yote ya tovuti ya Ofisi ya Mwandishi Mkuu '
        'wa Sheria" (general acceptance terms, no reuse restriction seen); footer "© 2026 OCPD, Haki zote '
        'zimehifadhiwa."',
        "wave": 1,
        "hosts": ["www.ocpd.go.tz"],
        "file_hosts": ["www.ocpd.go.tz"],
        "cadence": "weekly",
        "fetch": True,
        "pages": {
            "government gazette": {
                "url": "https://www.ocpd.go.tz/publications/government-gazette",
                "kind": "gazette",
            },
            "annual supplement 2025": {
                "url": "https://www.ocpd.go.tz/publications/annual-supplement-of-2025",
                "kind": "act",
                "version": "R.E. 2023 A.S. 2025",
            },
            "acts": {"url": "https://www.ocpd.go.tz/publications/act", "kind": "act"},
            "regulations": {"url": "https://www.ocpd.go.tz/publications/regulations", "kind": "regulation"},
        },
    },
    "parliament-subsidiary-constitution": {
        "name": "Parliament of Tanzania: subsidiary legislation (Sheria ndogo) and the Katiba",
        "publisher": "Parliament of Tanzania (Bunge la Tanzania)",
        "url": "https://www.parliament.go.tz/documents/subsidiary-legislation",
        "kinds": ["regulation", "rules", "order", "notice", "guideline", "constitution"],
        "listing": "The e-GA CMS pages 'subsidiary-legislation' (paged) and 'constitution-of-tanzania': each "
        "file link with its title and posting date; the GN number is in most files' names. Only file links "
        "are read, never page text: the site's disclaimer page carries injected gambling links. The Acts and "
        "Bills tables load from polis.bunge.go.tz (held: parliament-polis).",
        "robots": "None: /robots.txt answers 404. Nothing disallowed.",
        "terms": '"Maudhui yaliyomo katika Tovuti hii yanatolewa kwa umma bila kuwa na dhamana yoyote ya Ofisi '
        'ya Bunge." (disclaimer, which carries injected spam links); copyright page "Hakimiliki ©2020. '
        'Mamlaka ya Serikali Mtandao. Haki zote zimehifadhiwa."',
        "wave": 1,
        "hosts": ["www.parliament.go.tz"],
        "file_hosts": ["www.parliament.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "subsidiary legislation": {
                "url": "https://www.parliament.go.tz/documents/subsidiary-legislation",
                "kind": "regulation",
            },
            "constitution": {
                "url": "https://www.parliament.go.tz/documents/constitution-of-tanzania",
                "kind": "constitution",
            },
        },
    },
    "bot": {
        "name": "Bank of Tanzania: Acts, regulations, rules, guidelines, circulars and procedures",
        "publisher": "Bank of Tanzania (Benki Kuu ya Tanzania)",
        "url": "https://www.bot.go.tz/BankSupervision/Regulations",
        "kinds": ["act", "regulation", "rules", "order", "notice", "guideline", "circular", "directive"],
        "listing": "The Bank Supervision page's tabs (Acts, Regulations, Circulars, Guidelines, Procedures, "
        "Codes of conduct; the annual reports tab is left out) and the publication filters 37 (Acts), 38 "
        "(regulations), 44 (rules) and 40 (guidelines), in Swahili and in English (?lang=en: the two name different files), and "
        "the English frameworks page (/DFDI/Frameworks, its rules only): each table row's file link and "
        "title, with the posting date where the table gives one.",
        "robots": "None: /robots.txt answers 404. Nothing disallowed.",
        "terms": '"Hatimiliki ya Benki Kuu ya Tanzania © 2026" (footer only)',
        "wave": 1,
        "hosts": ["www.bot.go.tz"],
        "file_hosts": ["www.bot.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "bank supervision": {"url": "https://www.bot.go.tz/BankSupervision/Regulations", "kind": None},
            "acts": {"url": "https://www.bot.go.tz/Publications/Filter/37", "kind": "act"},
            "regulations": {"url": "https://www.bot.go.tz/Publications/Filter/38", "kind": "regulation"},
            "rules": {"url": "https://www.bot.go.tz/Publications/Filter/44", "kind": "rules"},
            "guidelines": {"url": "https://www.bot.go.tz/Publications/Filter/40", "kind": "guideline"},
            # The same lists in English name other files (owner, 2026-12-08, banking and fintech survey:
            # the English regulations list held 11 files the Swahili one does not, among them the Fintech
            # Regulatory Sandbox Regulations 2024 and the Electronic Money Regulations 2015).
            "acts (English)": {"url": "https://www.bot.go.tz/Publications/Filter/37?lang=en", "kind": "act"},
            "regulations (English)": {
                "url": "https://www.bot.go.tz/Publications/Filter/38?lang=en",
                "kind": "regulation",
            },
            "rules (English)": {
                "url": "https://www.bot.go.tz/Publications/Filter/44?lang=en",
                "kind": "rules",
            },
            "guidelines (English)": {
                "url": "https://www.bot.go.tz/Publications/Filter/40?lang=en",
                "kind": "guideline",
            },
            # Financial inclusion and consumer protection: rules on fees, complaints and the sandbox, among
            # policy frameworks, project plans and teaching guides, which are left out by title.
            "frameworks (English)": {
                "url": "https://www.bot.go.tz/DFDI/Frameworks?lang=en",
                "kind": "guideline",
                "keep": r"\bregulations?\b|\brules\b|\bguidelines?\s+(?:on|for\s+handling)\b|\bregulatory\s+sandbox\b",
                "keep_why": "on the frameworks page but not a rule (a policy framework, project plan or "
                "teaching guide)",
            },
        },
        "within": "table",
        # the Bank Supervision page's tabs, by the id of their pane
        "panes": {
            "nav-Acts": "act",
            "nav-Regulations": "regulation",
            "nav-Circulars": "circular",
            "nav-Guidelines": "guideline",
            "nav-Procedures": "guideline",
            "nav-Conduct": "guideline",
        },
        "left_out_panes": ["nav-AnnualReports"],
    },
    "tra": {
        "name": "Tanzania Revenue Authority: Acts, regulations, EAC Gazette issues and practice notes",
        "publisher": "Tanzania Revenue Authority",
        "url": "https://www.tra.go.tz/resource-center/8",
        "kinds": ["act", "regulation", "rules", "order", "notice", "gazette", "guideline"],
        "listing": "The resource centre's tables 8 (Acts), 12 (regulations and orders), 60 (EAC Gazette) and "
        "62 (practice notes): each row's file link and title. The menu's tariff and spreadsheet links are "
        "not rows and are left out.",
        "robots": "User-agent: * disallows /cp/, /member/, /search/, /templates/, /cache/; allows / and /sw/. "
        "Files under /images/uploads/ allowed.",
        "terms": '"Copyrights © 2026" (footer only)',
        "wave": 1,
        "hosts": ["www.tra.go.tz"],
        "file_hosts": ["www.tra.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "acts": {"url": "https://www.tra.go.tz/resource-center/8", "kind": "act"},
            "regulations": {"url": "https://www.tra.go.tz/resource-center/12", "kind": "regulation"},
            "eac gazette": {"url": "https://www.tra.go.tz/resource-center/60", "kind": "gazette"},
            "practice notes": {"url": "https://www.tra.go.tz/resource-center/62", "kind": "guideline"},
        },
        "within": "table",
    },
    "cmsa": {
        "name": "Capital Markets and Securities Authority: principal legislation and regulations",
        "publisher": "Capital Markets and Securities Authority",
        "url": "https://www.cmsa.go.tz/publications/1",
        "kinds": ["act", "regulation", "rules", "order", "guideline"],
        "listing": "The e-GA CMS publication categories 1 (principal legislation) and 12 (regulations), each "
        "paged: each file link with its title. Category 15 (EAC Council Directives, regional instruments) "
        "is left out.",
        "robots": EGA_ROBOTS_OPEN,
        "terms": '"All Rights Reserved. ©" (footer only)',
        "wave": 1,
        "hosts": ["www.cmsa.go.tz"],
        "file_hosts": ["www.cmsa.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "principal legislation": {"url": "https://www.cmsa.go.tz/publications/1", "kind": "act"},
            "regulations": {"url": "https://www.cmsa.go.tz/publications/12", "kind": "regulation"},
        },
    },
    "pdpc": {
        "name": "Personal Data Protection Commission: the Act of 2022 and its regulations of 2023",
        "publisher": "Personal Data Protection Commission",
        "url": "https://pdpc.go.tz/policies-and-legislations/",
        "kinds": ["act", "regulation"],
        "listing": "The policies and legislations page's links to each law's own page (the Act's page and "
        "/publications/<name>/), and on each, its PDF under /documents/<n>/. The pages echo injected SQL "
        "text as search links (/search/?q=...): those are dropped unread and never recorded. www.pdpc.go.tz "
        "fails the certificate's name check; the certificate's own host, pdpc.go.tz, is used.",
        "robots": "robots.txt answers with the site's page: no restrictions declared.",
        "terms": '"©2026 Personal Data Protection Commission" (footer only)',
        "wave": 1,
        "hosts": ["pdpc.go.tz"],
        "file_hosts": ["pdpc.go.tz"],
        "cadence": "monthly",
        "fetch": True,
    },
    "fcc": {
        "name": "Fair Competition Commission: legal frameworks (Acts, regulations, rules)",
        "publisher": "Fair Competition Commission",
        "url": "https://www.fcc.go.tz/content/v1/legal-frameworks/published-frameworks/list",
        "kinds": ["act", "regulation", "rules", "order", "guideline"],
        "listing": "The site's data feed of published legal frameworks: each entry's English and Kiswahili "
        "title, description (the long title for Acts), attachment name, size and address, and dates. Merger "
        "decisions (the publications feed) wait for the owner's scope decision.",
        "robots": "robots.txt answers with the app's page: no restrictions declared.",
        "terms": "None seen in the feeds.",
        "wave": 1,
        "hosts": ["www.fcc.go.tz"],
        "file_hosts": ["www.fcc.go.tz"],
        "cadence": "monthly",
        "fetch": True,
    },
    # --- wave 2 ------------------------------------------------------------------------------------
    "tcra": {
        "name": "Tanzania Communications Regulatory Authority: Acts, regulations, rules, guidelines, codes",
        "publisher": "Tanzania Communications Regulatory Authority",
        "url": "https://www.tcra.go.tz/laws-and-guidelines/acts",
        "kinds": ["act", "regulation", "rules", "order", "notice", "guideline", "directive"],
        "listing": "The laws and guidelines pages (server-rendered, 12 a page, ?page=N): each document card's "
        "title, date, record page and download link (whose file name often gives the GN number). The data "
        "interface (/api/) is disallowed by robots.txt and never used.",
        "robots": "User-agent: * disallows /api/, /admin/, /sw/admin/; sitemap https://www.tcra.go.tz/sitemap_index.xml.",
        "terms": '"© 2026 Tanzania Communications Regulatory Authority. All rights reserved." (footer only)',
        "wave": 2,
        "hosts": ["www.tcra.go.tz"],
        "file_hosts": ["www.tcra.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "acts": {"url": "https://www.tcra.go.tz/laws-and-guidelines/acts", "kind": "act"},
            "regulations": {
                "url": "https://www.tcra.go.tz/laws-and-guidelines/regulations",
                "kind": "regulation",
            },
            "rules": {"url": "https://www.tcra.go.tz/laws-and-guidelines/rules", "kind": "rules"},
            "guidelines": {
                "url": "https://www.tcra.go.tz/laws-and-guidelines/guidelines",
                "kind": "guideline",
            },
            "codes": {"url": "https://www.tcra.go.tz/laws-and-guidelines/codes", "kind": "guideline"},
        },
    },
    "ewura": {
        "name": "Energy and Water Utilities Regulatory Authority: Acts and rules",
        "publisher": "Energy and Water Utilities Regulatory Authority (EWURA)",
        "url": "https://www.ewura.go.tz/publications/acts-and-regulation",
        "kinds": ["act", "regulation", "rules", "order", "notice"],
        "listing": "The e-GA CMS page 'acts-and-regulation': each file link with its title and date. The "
        "page's side list of latest documents is read only for laws (GN 290 of 2026 is there); prices, "
        "charters and notices are left out.",
        "robots": EGA_ROBOTS_OPEN,
        "terms": '"© 2026 EWURA, All Rights Reserved." (footer only)',
        "wave": 2,
        "hosts": ["www.ewura.go.tz"],
        "file_hosts": ["www.ewura.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "acts and regulation": {
                "url": "https://www.ewura.go.tz/publications/acts-and-regulation",
                "kind": "act",
            }
        },
    },
    "pura": {
        "name": "Petroleum Upstream Regulatory Authority: Acts, regulations, rules and orders, guidelines",
        "publisher": "Petroleum Upstream Regulatory Authority (PURA)",
        "url": "https://www.pura.go.tz/documents/acts",
        "kinds": ["act", "regulation", "rules", "order", "guideline"],
        "listing": "The e-GA CMS document pages (acts, regulations, rules-and-orders, guidelines), each paged: "
        "each file link with its title and posting date. Links off PURA's host (an advert on another "
        "regulators' site) are rejected.",
        "robots": "User-agent: (empty) / Allow: (empty): no restriction.",
        "terms": '"© 2026 PURA, All Rights Reserved." (footer only)',
        "wave": 2,
        "hosts": ["www.pura.go.tz"],
        "file_hosts": ["www.pura.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "acts": {"url": "https://www.pura.go.tz/documents/acts", "kind": "act"},
            "regulations": {"url": "https://www.pura.go.tz/documents/regulations", "kind": "regulation"},
            "rules and orders": {"url": "https://www.pura.go.tz/documents/rules-and-orders", "kind": "rules"},
            "guidelines": {"url": "https://www.pura.go.tz/documents/guidelines", "kind": "guideline"},
        },
    },
    "tira": {
        "name": "Tanzania Insurance Regulatory Authority: the Insurance Act, regulations, guidelines, circulars",
        "publisher": "Tanzania Insurance Regulatory Authority (TIRA)",
        "url": "https://www.tira.go.tz/publications/insurance-act",
        "kinds": ["act", "regulation", "rules", "order", "guideline", "circular", "directive"],
        "listing": "The e-GA CMS publication pages (insurance-act, insurace-regulations [sic], guidelines, "
        "circular), each paged: each file link with its title and date. Strategies, reports and glossaries "
        "on the circulars page are rejected.",
        "robots": "User-agent: * / Allow: /index.php; sitemap http://tira.eganet.go.tz//sitemap.xml.",
        "terms": '"© 2026 TIRA, All Rights Reserved." (footer and a copyright statement page, not read)',
        "wave": 2,
        "hosts": ["www.tira.go.tz"],
        "file_hosts": ["www.tira.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "insurance act": {"url": "https://www.tira.go.tz/publications/insurance-act", "kind": "act"},
            "regulations": {
                "url": "https://www.tira.go.tz/publications/insurace-regulations",
                "kind": "regulation",
            },
            "guidelines": {"url": "https://www.tira.go.tz/publications/guidelines", "kind": "guideline"},
            "circulars": {"url": "https://www.tira.go.tz/publications/circular", "kind": "circular"},
        },
    },
    "brela": {
        "timeout": 120,  # its home page timed out once in the survey
        "name": "Business Registrations and Licensing Agency: Acts and regulations",
        "publisher": "Business Registrations and Licensing Agency (BRELA)",
        "url": "https://www.brela.go.tz/documents/acts",
        "kinds": ["act", "regulation", "rules", "order", "notice", "guideline"],
        "listing": "The e-GA CMS document pages (acts, regulations), each paged: each file link with its title "
        "and posting date. Regional protocols (Harare, Banjul) on the regulations page are treaties, not "
        "Tanzanian law, and are left out.",
        "robots": EGA_ROBOTS_OPEN,
        "terms": '"© 2026 BRELA, Haki zote zimehifadhiwa." (footer only)',
        "wave": 2,
        "hosts": ["www.brela.go.tz"],
        "file_hosts": ["www.brela.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "acts": {"url": "https://www.brela.go.tz/documents/acts", "kind": "act"},
            "regulations": {"url": "https://www.brela.go.tz/documents/regulations", "kind": "regulation"},
        },
    },
    "tiseza": {
        "name": "Tanzania Investment and Special Economic Zones Authority: the Act of 2025 and guidelines",
        "publisher": "Tanzania Investment and Special Economic Zones Authority (TISEZA)",
        "url": "https://www.tiseza.go.tz/",
        "kinds": ["act", "regulation", "rules", "guideline"],
        "listing": "The home page's latest documents (the Investment and Special Economic Zones Act 2025 is "
        "there) and the publications category 'Policy and Guidelines': file links whose titles name a law "
        "or guideline. Budget speeches, adverts, fee tables, factsheets and investment guides are left out.",
        "robots": EGA_ROBOTS_OPEN,
        "terms": '"© 2026 TISEZA, All Rights Reserved." (footer only)',
        "wave": 2,
        "hosts": ["www.tiseza.go.tz"],
        "file_hosts": ["www.tiseza.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "home": {"url": "https://www.tiseza.go.tz/", "kind": None, "laws_only": True},
            "policy and guidelines": {
                "url": "https://www.tiseza.go.tz/publications/applications-2",
                "kind": "guideline",
            },
        },
    },
    "oag-acts": {
        "name": "Office of the Attorney General: Acts (mostly Revised Edition chapters)",
        "publisher": "Office of the Attorney General (Ofisi ya Mwanasheria Mkuu wa Serikali)",
        "url": "https://www.oag.go.tz/documents/act",
        "kinds": ["act", "ordinance"],
        "listing": "The e-GA CMS Acts pages (about 40, 10 a page, ?page=N): each file link with its title. "
        "Titles are in title case with typos; some Acts appear in two versions ('R.e 2022', 'R.e 2019'). "
        "Mostly the Revised Edition chapters the e-Library has (osg-principal): likely duplicates are "
        "flagged by title.",
        "robots": EGA_ROBOTS_OPEN,
        "terms": '"© 2026. OAG - All Rights Reserved." (footer only)',
        "wave": 2,
        "hosts": ["www.oag.go.tz"],
        "file_hosts": ["www.oag.go.tz"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {"acts": {"url": "https://www.oag.go.tz/documents/act", "kind": "act"}},
    },
    # --- wave 3: banking and fintech (survey of 2026-12-08, docs/research/banking-fintech-2026-12-08/) ---
    # Owner, 2026-12-10 ("okay proceed"): the banking and fintech sites with no terms issue added as sources
    # and catalogued (listing pages only). Fetching waits for the owner's approval of the kept list
    # (docs/review-lists/tz-banking-titles-2026-12-10.csv). The Deposit Insurance Board (www.dib.go.tz) is
    # not added: its TLS certificate failed in the survey.
    "fiu": {
        "name": "Financial Intelligence Unit: AML/CFT Acts, regulations and compliance guidelines",
        "publisher": "Financial Intelligence Unit (FIU)",
        "url": "https://www.fiu.go.tz/publications/compliance-guidelines-notes",
        "kinds": ["act", "regulation", "rules", "order", "notice", "guideline", "directive"],
        "listing": "The e-GA CMS publication pages for the principal Acts, their amendments, the regulations "
        "and their amendments, the related legislation (paged), the earlier editions (archive), the "
        "subsidiary legislation and the compliance guidelines: each page's own list of file links with "
        "title and posting date. Every page also carries the same side panel of all document folders "
        "(MoUs, conventions, annual and risk assessment reports, strategies): it is left out. The MoU, "
        "convention, report, policy, enforcement and form pages are not read. The Zanzibar Act (AMLPOCA "
        "2009) and its amendments and regulations are listed without a file (Zanzibar is noted only).",
        "robots": EGA_ROBOTS_OPEN + " (https://www.fiu.go.tz/robots.txt, read 2026-12-10)",
        "terms": 'No terms page found; footer only: "© 2026 FIU, All Rights Reserved." (banking and fintech '
        "survey, 2026-12-08)",
        "wave": 3,
        "hosts": ["www.fiu.go.tz"],
        "file_hosts": ["www.fiu.go.tz"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
        "leave_out": "div.documents-area",
        "zanzibar": r"\bznz\b|\bAMLPOCA?\b|anti[- ]?money[- ]?laundering(?:\s+and)?\s+proceeds\s+of\s+crime",
        "pages": {
            "principal acts": {
                "url": "https://www.fiu.go.tz/publications/amla-and-amlpoca-act",
                "kind": "act",
            },
            "amendments of the acts": {
                "url": "https://www.fiu.go.tz/publications/amlcft-cpf-amendments-legislation",
                "kind": "act",
            },
            "regulations": {
                "url": "https://www.fiu.go.tz/publications/aml-cft-cpf-regulations",
                "kind": "regulation",
            },
            "amendments of the regulations": {
                "url": "https://www.fiu.go.tz/publications/amlcft-cpf-amendments-regulations",
                "kind": "regulation",
            },
            "related legislation": {
                "url": "https://www.fiu.go.tz/publications/amlcft-cpf-related-legislation",
                "kind": "act",
            },
            "principal legislation (archive)": {
                "url": "https://www.fiu.go.tz/publications/archive",
                "kind": "act",
            },
            "subsidiary legislation": {
                "url": "https://www.fiu.go.tz/publications/subsidiary-legislations",
                "kind": "regulation",
            },
            "compliance guidelines": {
                "url": "https://www.fiu.go.tz/publications/compliance-guidelines-notes",
                "kind": "guideline",
            },
        },
    },
    # --- held ----------------------------------------------------------------------------------------
    "osg-judgments": {
        "name": "Office of the Solicitor General e-Library: judgments (Court of Appeal, High Court)",
        "publisher": "Office of the Solicitor General",
        "url": f"{OSG}/server/api/discover/browses/title/items?scope=926797b0-0b21-4744-ae10-74eed81b72f5",
        "kinds": [],
        "listing": "Not read while held.",
        "robots": OSG_ROBOTS,
        "terms": OSG_TERMS,
        "wave": None,  # in no approved wave
        "hosts": ["elibrary.osg.go.tz"],
        "file_hosts": [],
        "cadence": "monthly",
        "fetch": False,
        "held": "optional in the survey and not approved; judgments wait for a privacy policy (POL-04), and "
        "these look like TanzLII copies (CC BY-NC)",
    },
    "osg-bills": {
        "name": "Office of the Solicitor General e-Library: Bills (2023 and 2025 Bill Supplements)",
        "publisher": "Office of the Solicitor General",
        "url": f"{OSG}/server/api/core/communities/0edb0122-d3b3-4673-a5e2-5b97fd675071",
        "kinds": [],
        "listing": "Not read while held.",
        "robots": OSG_ROBOTS,
        "terms": OSG_TERMS,
        "wave": None,  # in no approved wave
        "hosts": ["elibrary.osg.go.tz"],
        "file_hosts": [],
        "cadence": "monthly",
        "fetch": False,
        "held": "optional in the survey and not approved (bills wait for the owner's scope decision)",
    },
    "judiciary-emaktaba": {
        "name": "Judiciary of Tanzania e-Maktaba: judgments, Tanzania Law Reports, legislation, gazettes",
        "publisher": "Judiciary of Tanzania (Mahakama ya Tanzania)",
        "url": "https://emaktaba.judiciary.go.tz/",
        "kinds": [],
        "listing": "Not read while held.",
        "robots": "None (404); pages carry meta robots 'noindex'.",
        "terms": 'Terms of Use, "5. Prohibited Activities: Users shall not: ... Perform automated scraping, bulk '
        'downloading, or data extraction without authorization."',
        "wave": None,  # in no approved wave
        "hosts": ["emaktaba.judiciary.go.tz"],
        "file_hosts": [],
        "cadence": "monthly",
        "fetch": False,
        "held": "its terms forbid automated scraping, bulk downloading or data extraction without "
        "authorisation: wait for the Judiciary's authorisation (survey decision 5)",
    },
    "parliament-polis": {
        "name": "Parliament of Tanzania POLIS: the Acts and Bills feeds",
        "publisher": "Parliament of Tanzania (Bunge la Tanzania)",
        "url": "https://polis.bunge.go.tz/api/acts/async",
        "kinds": [],
        "listing": "Not read while held.",
        "robots": "Not readable (TLS failure in the survey).",
        "terms": "Not reached.",
        "wave": None,  # in no approved wave
        "hosts": ["polis.bunge.go.tz"],
        "file_hosts": [],
        "cadence": "monthly",
        "fetch": False,
        "held": "not in the approved waves; its server sends its certificate without the intermediate "
        "(verification fails), survey decision 5",
    },
    "mining-commission": {
        "name": "Mining Commission (Tume ya Madini)",
        "publisher": "Mining Commission",
        "url": "https://www.tumemadini.go.tz/",
        "kinds": [],
        "listing": "Not read while held.",
        "robots": "Not readable (TLS failure in the survey).",
        "terms": "Not reached.",
        "wave": None,  # in no approved wave
        "hosts": ["www.tumemadini.go.tz"],
        "file_hosts": [],
        "cadence": "monthly",
        "fetch": False,
        "held": "not in the approved waves; its server sends its certificate without the intermediate "
        "(verification fails); mining law comes through the e-Library's GNs meanwhile",
    },
    "ocpd-online-laws": {
        "name": "Drafters' online laws system (Sheria za Mtandaoni)",
        "publisher": "Office of the Attorney General / Office of the Chief Parliamentary Draftsman",
        "url": "http://154.118.230.207/public",
        "kinds": [],
        "listing": "Not read while held.",
        "robots": "Not readable (HTTP 503 in the survey).",
        "terms": "Not reached.",
        "wave": None,  # in no approved wave
        "hosts": [],
        "file_hosts": [],
        "cadence": "monthly",
        "fetch": False,
        "held": "answered 503 on a bare address over plain HTTP; oagmis.agctz.go.tz has no address record: "
        "ask OCPD for an HTTPS address (survey decision 5)",
    },
}
