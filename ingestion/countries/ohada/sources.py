"""OHADA's approved sources, with the other regional business-law bodies its member states share (BCEAO,
CIMA, OAPI, UEMOA): wave 1 of the survey of 6 December 2026 (private-staging/ohada-survey/), which the
owner approved for cataloguing and fetching on 2026-12-06 ("We also need the OHADA"); ingestion/registry.py
enables "ohada" for both. Wave 3 (banking and fintech, owner 2026-12-10) adds the Commission Bancaire de
l'UMOA and GABAC, catalogued only until the owner approves their kept lists. Each source records its
body ("publisher"), where its listing is, what robots.txt and the site's terms say (quoted from the
survey), and its cadence.

ohada.org is OHADA's official portal; ohada.com (UNIDA, a Paris association) is not, and is never used.
Files linked only on Google Drive or SharePoint (off the bodies' own hosts) are listed without a file and
never fetched. CCJA decisions in OHADA's digital library are wave 2 (the library asks for 30 seconds
between requests, and judgments need a privacy assessment first): held. www.uemoa.int fails TLS (its
server leaves out the intermediate certificate): its source is run, recorded as stopped, never bypassed.
"""

TYPES = (
    "treaty",  # the OHADA Treaty (1993) and its revision (2008)
    "agreement",  # OAPI's Bangui Agreement
    "act",  # an OHADA Uniform Act (regional legislation binding the member states; record type uniform_act)
    "rules",  # the CCJA Arbitration Rules
    "code",  # the CIMA insurance code
    "regulation",  # a UEMOA or CIMA regulation, or one of the UEMOA organs ("règlement"; regional regulation)
    "directive",  # a UEMOA directive (regional directive)
    "order",  # a decision of the UMOA Council of Ministers ("décision"; record type decision)
    "instructions",  # a BCEAO instruction
    "circular",  # a CIMA (CRCA or Secretariat) circular
    "regulatory_notice",  # a BCEAO "avis"
    "law",  # a uniform law (loi uniforme), adopted regionally and enacted by each state
    "charter",  # statutes of the central bank or of the union
    "gazette",  # the Journal officiel de l'OHADA, CIMA's Bulletins officiels
    "compilation",  # a volume of several texts (UEMOA's free-movement compilation, its common tariff)
    "guideline",  # a drafting guide
    "other",  # a BCEAO text whose type the listing names in no known word
)

BIBLIO_ROBOTS = (
    "User-agent: * / Crawl-delay: 30 / Disallow: /ajax_selector.php /ajax.php /cart_info.php /do_resa.php "
    "/empr.php /export.php /fb.php /print.php /rec_panier.php /subscribe.php /getimage.php /cms_vign.php "
    "/thumbnail.php. index.php (records) and doc_num.php (files) are not disallowed."
)
OHADA_ROBOTS = (
    "User-agent: * / Disallow: /wp-admin/ / Allow: /wp-admin/admin-ajax.php / Sitemap: "
    "https://www.ohada.org/wp-sitemap.xml. Everything else allowed."
)
OHADA_TERMS = (
    "None found on ohada.org (no terms, legal notice or copyright line). The digital library's footer: "
    '"Copyright © 2010-2024 - Tous droits réservés - OHADA"; its "Mentions légales" page has no body.'
)

SOURCES: dict[str, dict] = {
    "ohada-treaties": {
        "name": "OHADA official portal: the Treaty of 1993 and the revising Treaty of 2008 (web text)",
        "publisher": "OHADA (Secrétariat Permanent, Yaoundé)",
        "url": "https://www.ohada.org/wp-json/wp/v2/posts?categories=80&per_page=100",
        "kinds": ["treaty"],
        "listing": "The portal's WordPress data interface: the posts of the category 'Textes de référence' "
        "(id 80), each with its full text. The two treaties are web pages (the page is the text): an item "
        "per page, with the place and date of adoption the page gives. The category's 'Règlements & "
        "décisions' post (summaries, no files) is left out. No consolidated treaty is published.",
        "robots": OHADA_ROBOTS,
        "terms": OHADA_TERMS,
        "wave": 1,
        "hosts": ["www.ohada.org"],
        "file_hosts": ["www.ohada.org"],
        "cadence": "monthly",
        "fetch": True,
    },
    "ohada-uniform-acts": {
        "name": "OHADA Uniform Acts: the portal's dated page for each Act and its files (portal, digital library)",
        "publisher": "OHADA (Secrétariat Permanent, Yaoundé)",
        "url": "https://www.ohada.org/wp-json/wp/v2/posts?categories=70,71&per_page=100",
        "kinds": ["act", "rules"],
        "listing": "The portal's WordPress data interface: the posts of 'Actes Uniformes en vigueur' and "
        "'Actes Uniformes' (ids 70, 71), French and English, each with its full content: the Act's title, "
        "date and place of adoption, Journal officiel date and entry into force, and its file links (the "
        "digital library's doc_num.php, the portal's own uploads). A library record linked instead of a "
        "file is read for its files (one request each, at the library's Crawl-delay of 30 s). A file linked "
        "only from a page's download tab and claimed by another Act's presentation is a page error: left "
        "out. Google Drive links are listed without a file; unofficial English translations are listed "
        "without a file until the owner decides on OHADA's other language versions; the draft labour Act "
        "and the studies of new areas are left out.",
        "robots": f"www.ohada.org: {OHADA_ROBOTS} biblio.ohada.org: {BIBLIO_ROBOTS}",
        "terms": OHADA_TERMS,
        "wave": 1,
        "hosts": ["www.ohada.org", "biblio.ohada.org"],
        "file_hosts": ["www.ohada.org", "biblio.ohada.org"],
        "cadence": "monthly",
        "fetch": True,
        "delay": 30,  # biblio.ohada.org's Crawl-delay
        "english": "https://www.ohada.org/wp-json/wp/v2/posts?categories=70,71&per_page=100&lang=en",
    },
    "ohada-jo": {
        "name": "Journal officiel de l'OHADA (issues N° 1 to N° 30 and special editions)",
        "publisher": "OHADA (Secrétariat Permanent, Yaoundé)",
        "url": "https://www.ohada.org/wp-json/wp/v2/posts?categories=342&per_page=100",
        "kinds": ["gazette"],
        "listing": "The portal's WordPress data interface: the posts of the category 'Journal Officiel' (id "
        "342), whose content embeds or links each issue's file, and the media feed (PDFs, 100 a request, "
        "paged by x-wp-totalpages), which names the files of posts whose content is empty and gives sizes. "
        "Every Journal officiel file is kept (re-uploads marked reupload_of the first upload); other PDFs "
        "of the media feed are left out. An issue linked only on SharePoint (N° 30) is listed without a "
        "file. Sizes the listing does not give come from the survey's HEAD requests.",
        "robots": OHADA_ROBOTS,
        "terms": OHADA_TERMS,
        "wave": 1,
        "hosts": ["www.ohada.org"],
        "file_hosts": ["www.ohada.org"],
        "cadence": "monthly",
        "fetch": True,
        "media": "https://www.ohada.org/wp-json/wp/v2/media?per_page=100&mime_type=application/pdf",
        # what the survey's HEAD requests of 2026-12-06 gave, where the media feed gives no size
        "sizes": {
            "https://www.ohada.org/wp-content/uploads/2016/05/JO_OHADA_journal_officiel_n_01.pdf": 20784642,
            "https://www.ohada.org/wp-content/uploads/2016/05/JO_OHADA_journal_officiel_n_15.pdf": 18192678,
            "https://www.ohada.org/wp-content/uploads/2016/05/JO_OHADA_journal_officiel_n_28.pdf": 45744472,
        },
    },
    "ccja-decisions": {
        "name": "CCJA judgments, orders and advisory opinions (OHADA's digital library)",
        "publisher": "OHADA (Cour Commune de Justice et d'Arbitrage, Abidjan)",
        "url": "https://biblio.ohada.org/index.php?lvl=cmspage&pageid=6&id_rubrique=131",
        "kinds": [],
        "listing": "Not read in wave 1.",
        "robots": BIBLIO_ROBOTS,
        "terms": 'Library footer: "Copyright © 2010-2024 - Tous droits réservés - OHADA".',
        "wave": 2,
        "hosts": ["biblio.ohada.org"],
        "file_hosts": ["biblio.ohada.org"],
        "cadence": "monthly",
        "fetch": False,
        "delay": 30,
        "held": "wave 2: the library asks for 30 seconds between requests (about 67 hours for the set), and "
        "judgments name parties and counsel, so a POL-04 privacy assessment comes first",
    },
    "bceao": {
        "name": "BCEAO: Réglementations (instructions, avis, UMOA decisions, UEMOA directives and regulations, "
        "uniform laws)",
        "publisher": "BCEAO (Banque Centrale des États de l'Afrique de l'Ouest, Dakar)",
        "url": "https://www.bceao.int/fr/reglementations",
        "kinds": [
            "instructions",
            "regulatory_notice",
            "order",
            "directive",
            "regulation",
            "law",
            "charter",
            "guideline",
            "compilation",
            "other",
        ],
        "listing": "The Réglementations listing (?page=0 to its last page, 12 a page): each entry's type, "
        "title and 'Publié le' date and its record page; each record page for its summary (the date the "
        "text was taken, its entry into force) and its own files (the 'Télécharger' links, not the "
        "sidebar's reports). The search pages (/search/) are never used.",
        "robots": "Drupal default: disallows /core/, /profiles/, /admin/, /search/, /node/add/, /user/login and "
        "similar. /fr/reglementations and /sites/default/files/ allowed.",
        "terms": "\"Le titulaire des droits d'auteur portant sur l'ensemble du contenu de ce site est la BCEAO "
        "(...) les utilisateurs du site Internet de la BCEAO peuvent disposer librement des informations "
        "qu'ils y trouvent aux conditions suivantes : lorsque ces informations sont diffusées ou reproduites, "
        "elles doivent apparaître avec exactitude et la BCEAO doit être mentionnée comme source ; lorsque des "
        "informations figurent dans des documents commercialisés (...) la personne (...) doit informer les "
        "acheteurs (...) que les informations peuvent être obtenues gratuitement via le site Internet de la "
        "BCEAO ; toute modification des informations par l'utilisateur (...) doit être mentionnée "
        'explicitement" (https://www.bceao.int/fr/content/mentions-legales)',
        "wave": 1,
        "hosts": ["www.bceao.int"],
        "file_hosts": ["www.bceao.int", "bceao.int"],
        "cadence": "weekly",
        "fetch": True,
        # The Union's founding texts are not in the Réglementations listing (owner, 2026-12-08, banking and
        # fintech survey): the institutional page links them among reports and bulletins, so only titles
        # naming one are kept. robots.txt allows /fr/content/ and /sites/default/files/.
        "institutional": {
            "url": "https://www.bceao.int/fr/content/cadre-institutionnel",
            "titles": (
                (r"^trait[ée] de l.union mon[ée]taire", "treaty"),
                (r"^statuts de la banque centrale", "charter"),
                (r"^(?:annexe [àa] la )?convention r[ée]gissant la commission bancaire", "agreement"),
            ),
        },
        "seeds": [
            {
                "url": "https://www.bceao.int/sites/default/files/2017-11/ch3chapitre_3_-_reglementation_relative"
                "_au_systeme_de_partage_d_information_sur_le_credit.pdf",
                "type": "compilation",
                "found_by": "the banking and fintech survey of 2026-12-08",
                "listed": {
                    "title": "Recueil des textes légaux et réglementaires, chapitre 3 : réglementation relative "
                    "au système de partage d'information sur le crédit",
                    "year": 2017,
                    "language": "fr",
                    "holds": "the uniform law on credit information bureaux (adopted 28 June 2013), found in no "
                    "other file",
                    "size_bytes": 1263645,
                    "survey_note": "HEAD 200 application/pdf on 2026-12-08; in no listing",
                },
            }
        ],
    },
    "cima": {
        "name": "CIMA: Code des assurances, regulations of the Council of Ministers, CRCA and Secretariat "
        "regulations and circulars, Bulletins officiels",
        "publisher": "CIMA (Conférence Interafricaine des Marchés d'Assurances, Libreville)",
        "url": "https://cima-afrique.org/reglements-du-conseil-des-ministres/",
        "kinds": ["code", "regulation", "circular", "gazette"],
        "listing": "On cima-afrique.org (never cima-afrique.net, whose certificate does not match its name): "
        "the Council of Ministers' regulations and the CRCA's and Secretariat's regulations and circulars, "
        "a page per year tab (?y=<term>), each a table of date of signature, title and file; the Bulletins "
        "officiels page (edition, size as listed, file); the Code's web edition, for its PDF link. Decisions "
        "of the CMA and the CRCA (the CRCA's name sanctioned insurers) and interpretations are left for a "
        "later wave.",
        "robots": "WordPress default: Disallow /wp-admin/, Allow /wp-admin/admin-ajax.php; sitemap "
        "wp-sitemap.xml. Everything else allowed.",
        "terms": '"Copyright © CIMA 2026. All rights reserved." (footer only; no terms page seen)',
        "wave": 1,
        "hosts": ["cima-afrique.org"],
        "file_hosts": ["cima-afrique.org"],
        "cadence": "monthly",
        "fetch": True,
        "pages": {
            "regulations": "https://cima-afrique.org/reglements-du-conseil-des-ministres/",
            "crca": "https://cima-afrique.org/reglements-et-circulaires-de-la-crca/",
            "bulletins": "https://cima-afrique.org/les-bulletins-officiels-de-la-cima/",
            "code": "https://cima-afrique.org/wp-content/code-cima/fr/CODE%20CIMA%202019.html",
        },
    },
    "oapi": {
        "name": "OAPI: the Bangui Agreement (revised 14 December 2015) with its ten annexes",
        "publisher": "OAPI (Organisation Africaine de la Propriété Intellectuelle, Yaoundé)",
        "url": "https://oapi.int/cadre-juridique/accord-de-bangui/",
        "kinds": ["agreement"],
        "listing": "The Bangui Agreement page: its adoption and revision dates, its ten annexes, and a file "
        "per language version. The French and English versions are kept (wave 1); the Spanish, Portuguese "
        "and Arabic ones are listed without a file until the owner decides on them (wave 2).",
        "robots": "Yoast block: User-agent: * / Disallow: (empty, everything allowed) / Sitemap "
        "https://oapi.int/sitemap_index.xml.",
        "terms": '"© All rights reserved by OAPI 2026" (footer only)',
        "wave": 1,
        "hosts": ["oapi.int", "www.oapi.int"],
        "file_hosts": ["oapi.int", "www.oapi.int"],
        "cadence": "monthly",
        "fetch": True,
    },
    "uemoa-edocucenter": {
        "name": "UEMOA E-DOCUCENTER: the free-movement compilation, the financial regulation, the common "
        "external tariff, the drafting guide",
        "publisher": "UEMOA (Commission, Ouagadougou)",
        "url": "https://e-docucenter.uemoa.int/fr/telecharger-documents",
        "kinds": ["compilation", "regulation", "guideline"],
        "listing": "The download page (a table of number, title and file). Legal texts are kept; the "
        "Commission's management documents (plans, guides, charters, strategies, brochures) are left out.",
        "robots": "Drupal default: disallows /core/, /profiles/, /admin/, /search/, /user/register, "
        "/user/password and similar; /sites/default/files/ (documents) not disallowed.",
        "terms": '"Copyright © 2021 UEMOA. Tous droits réservés." (footer only); the platform is "à l\'usage du '
        'personnel de la commission".',
        "wave": 1,
        "hosts": ["e-docucenter.uemoa.int"],
        "file_hosts": ["e-docucenter.uemoa.int"],
        "cadence": "monthly",
        "fetch": True,
    },
    "uemoa-commission": {
        "name": "UEMOA Commission website (www.uemoa.int): Treaty, acts, Bulletin Officiel de l'Union",
        "publisher": "UEMOA (Commission, Ouagadougou)",
        "url": "https://www.uemoa.int/",
        "kinds": [],
        "listing": "Only robots.txt and the home page are asked for. On 2026-12-06 the server left out its "
        "intermediate certificate, so TLS verification fails: the source is recorded as stopped, and "
        "verification is never turned off or worked around.",
        "robots": "Not read (TLS failure in the survey).",
        "terms": "Not read (TLS failure in the survey).",
        "wave": 1,
        "hosts": ["www.uemoa.int"],
        "file_hosts": ["www.uemoa.int"],
        "cadence": "monthly",
        "fetch": False,  # nothing is listed while the site cannot be read
    },
    # Wave 3, banking and fintech (survey docs/research/banking-fintech-2026-12-08/ohada.md). Owner,
    # 2026-12-10: "okay proceed" to adding the banking and fintech sites with no terms issue as sources and
    # cataloguing them, listing pages only. Fetching waits for the owner's approval of the kept list.
    # beac.int, sgg.cg and cosumaf.org wait for a terms decision; amf-umoa.org shows its documents only
    # with JavaScript. None of them is a source.
    "cb-umoa": {
        "name": "Commission Bancaire de l'UMOA: Réglementation (uniform laws, conventions, UMOA decisions, "
        "UEMOA regulations, BCEAO instructions and avis, the Commission's circulars and letters-circular)",
        "publisher": "Commission Bancaire de l'UMOA (Secrétariat Général, Abidjan)",
        "url": "https://www.cb-umoa.org/fr/reglementation",
        "kinds": [
            "law",
            "agreement",
            "order",
            "regulation",
            "directive",
            "instructions",
            "regulatory_notice",
            "circular",
            "charter",
            "treaty",
            "guideline",
            "compilation",
            "other",
        ],
        "listing": "The Réglementation page links a page per subject (sources.CB_LEFT_OUT aside); each "
        "subject page is a list of entries (the date the entry was posted, the text's title, its "
        "'Télécharger' file), its further pages followed by the pager links as the site renders them. "
        "Titles come from the entries, not the file names (some files have 8.3 short names). A file listed "
        "under two subjects is one item with both listings. The search pages (/search/, /fr/recherche) "
        "are never used.",
        "robots": "Drupal default: disallows /core/, /profiles/, /admin/, /search/, /node/add/, /user/login "
        "and similar (with their /index.php/ forms). /fr/ pages and /sites/default/files/ allowed (survey "
        "2026-12-08; read again 2026-12-10).",
        "terms": '"Mentions particulières": "les utilisateurs du site Internet de la Commission Bancaire de '
        "l'UMOA peuvent disposer librement des informations qu'ils y trouvent aux conditions suivantes\" "
        "(the same conditional reuse clause as the BCEAO's: accurate reproduction, the source named, "
        "buyers of paid products told the texts are free on the site, changes stated) "
        "(https://www.cb-umoa.org/index.php/fr/mentions-particulieres)",
        "wave": 3,
        "hosts": ["www.cb-umoa.org"],
        "file_hosts": ["www.cb-umoa.org"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
        "delay": 3,  # the survey's recommended delay
    },
    "gabac": {
        "name": "GABAC (CEMAC's anti-money-laundering body): CEMAC and GABAC regulations, directives and "
        "founding texts, from its media library",
        "publisher": "GABAC (Groupe d'Action contre le Blanchiment d'Argent en Afrique Centrale, Libreville)",
        "url": "https://gabac.org/wp-json/wp/v2/media?per_page=100&mime_type=application/pdf",
        "kinds": ["regulation", "directive", "treaty", "agreement", "order", "law"],
        "listing": "The site's WordPress media feed (PDFs, 100 a request, paged by x-wp-totalpages): each "
        "file's title, upload date and size. Only titles naming a legal instrument (règlement, directive, "
        "acte additionnel, accord, décision, loi, in French, English or Spanish) are kept; mutual "
        "evaluation and follow-up reports, speeches, job notices, terms of reference, brochures and "
        "plenary resolutions are left out by title. French and English versions are kept; Spanish ones are "
        "listed without a file until the owner decides on other language versions (as OAPI's). A file "
        "uploaded again is kept and marked reupload_of the first.",
        "robots": "WordPress default: User-agent: * / Disallow: /wp-admin/ / Allow: /wp-admin/admin-ajax.php "
        "(survey 2026-12-08; read again 2026-12-10). www.gabac.org redirects to gabac.org.",
        "terms": "Footer only: \"Copyright © 2015 Groupe d'Action contre le Blanchiment d'argent en Afrique "
        'Centrale (GABAC)". No terms page seen.',
        "wave": 3,
        "hosts": ["gabac.org", "www.gabac.org"],
        "file_hosts": ["gabac.org", "www.gabac.org"],
        "cadence": "monthly",
        "fetch": True,  # owner, 2026-12-10: "Approve the keep lists for fetching" (kept titles only)
        "delay": 3,  # the survey's recommended delay
    },
}

# Subject pages of the Commission Bancaire's Réglementation page that are not read, and why.
CB_LEFT_OUT = {
    "canevas-de-reporting": "reporting templates (forms for the supervised institutions), not legal texts",
}

HTML_SOURCES = frozenset({"ohada-treaties"})  # their items are web pages, not files
