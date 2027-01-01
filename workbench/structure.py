"""Legal structure of reviewed text: parts, sections, articles and their spans (TXP-03).

Built from the canonical text's leaves (workbench.serialize) and the units they came from, by the
structure rules for the document's jurisdiction and type (RULES):

  ng-federal-act-1   Nigerian federal Acts and constitutional alterations: contents, preamble,
                     parts and chapters, sections, subsections, paragraphs, sub-paragraphs,
                     definitions, schedules and the Clerk's certificates after them; a section's
                     number printed without its period where it comes next ("148—(1)", "2 The …");
                     the Constitution's "We the People …" opening its preamble
  ng-federal-act-2   ng-federal-act-1 with the several provisions an amending section quotes ("new paragraphs
                     "(d)"-"(j)" —") held as its quotation, ended by its next clause; no document is read
                     by it yet (see NG_FEDERAL_ACT_2)
  eac-act-1          Acts of the East African Community: Nigeria's rules, with the Community's
                     long title ("An Act of the Community to …"), the Act's title on its cover,
                     lettered parts in schedules ("PART A—PROHIBITED GOODS") and a schedule's line
                     of the sections it serves ("(ss. 18, 19, and 20.)")
  ke-act-1           Kenyan Acts as the Kenya Gazette Supplement prints them: Nigeria's rules, with
                     Kenya's long title ("AN ACT of Parliament to …") and the Act's title after the
                     gazette's cover
  za-act-1           South African Acts as the Government Gazette prints them: the gazette's notices,
                     the long title and enacting words, then the contents; chapters with parts A, B …
                     inside them; a section's heading printed above it; definitions in ‘‘ ’’
  ug-act-1           Ugandan Acts and constitutional amendments: the Parliamentary Library's stamp and the
                     President's assent as notices, the title with its revised edition's chapter above it
                     ("CHAPTER 350"), the arrangement of sections with its schedules, ended by the title,
                     the long title or a section printed with its first subsection ("1. (1) …"); a
                     margin note left in the words before its number, PART and DIVISION, schedules
                     headed by the sections they serve ("Schedule. s. 2."), quotations, running heads,
                     the printer's certificate a notice, and an amending Act of one unnumbered section;
                     a text without sections is an error, and English only
  ug-instrument-1    Ugandan statutory instruments, regulations and rules: Nigeria's instruments, with the
                     Statutory Instruments Supplement's masthead and the Library's stamp as notices, the
                     arrangement of regulations ended by the title printed again (in any case) and read
                     where the reading lost its heading, a number restored twice in it read as an entry,
                     "(Under section …)" opening the preamble, "SCHEDULES." over the schedules, quotations,
                     the signer's "NAME, Minister of …" closing the text and "Cross References" after it;
                     a text without sections is an error, and English only
  gh-act-1           Ghanaian Acts: unnumbered group headings, a section's heading printed above it,
                     and the first group heading after "PASSED by Parliament …" opening the body
  gh-act-2           gh-act-1 with the text an amending section quotes held as that section's quotation,
                     told from the Act's own words by its marks, and an amending section's heading that
                     names a schedule left as a heading; no document is read by it yet (see GH_ACT_2)
  gh-instrument-1    Ghana's legislative, constitutional and executive instruments, regulations, rules
                     and a regulator's orders: gh-act-1's headings above their provisions, with the
                     arrangement of regulations or rules (on several pages, its title printed at each
                     page's head), "IN exercise of the powers …" opening the body, the newer print's
                     "Regulation 1—Purpose" as a provision's heading, parts numbered in words ("PART
                     ONE"), a rules of court's Orders qualifying their rules, schedules, and the
                     instrument's title at the head of each page a running head
  gh-decree-1        Ghana's decrees and Laws of the military governments (N.R.C.D., P.N.D.C.L. …),
                     revised editions among them: read as gh-instrument-1, versioned apart because they
                     are primary legislation
  gh-guidance-1      Ghanaian regulators' directives, guidelines, circulars, codes and notices: read as
                     gh-instrument-1, with decimal numbering ("3.1.1.") and a contents printed as a
                     table ended by the first long numbered paragraph; versioned apart because guidance
                     is not legislation
  ng-subsidiary-1    Nigeria's regulations, orders, rules and practice directions, as the Official
                     Gazette and the regulators print them: Nigeria's rules, with the Gazette's cover a
                     notice, the instrument's title, the arrangement of regulations or rules, the
                     commencement and "In exercise of the powers …" or an order's recitals as the
                     preamble, "3.—(1)", a heading that prints its provision's number ("1. Purpose"),
                     decimal numbering nested by number (the civil aviation regulations' "19.6.1"), a
                     rules of court's Orders qualifying their rules (order_5__sec_1), appendices and
                     annexes as schedules, "MADE at …", "Dated this …" and the explanatory note as
                     notices, with an order's appendices after its date; a margin note left in the words
                     before the next number ("Interpretation 1. In these …") and running heads are reported
  ng-guidance-1      Nigerian regulators' guidelines and circulars: read as ng-subsidiary-1, versioned
                     apart because guidance is not legislation
  ng-guidance-2      ng-guidance-1 with a number printed against its heading read too ("5.1.Power
                     Projects"); no document is read by it yet (see NG_GUIDANCE_2)
  ng-colonial-1      Nigeria's colonial and regional legislation of 1908–1964 the bound volumes hold (a
                     Region's Laws, Ordinances, Proclamations, and the legal notices, bye-laws,
                     instruments and declarations made under them): ng-subsidiary-1, with the long title
                     under the Governor's name and style, "Enacted by the Governor", "BE IT ENACTED" and
                     "DATE OF COMMENCEMENT" opening the preamble, a part titled after its separators
                     ("PART I.—INTRODUCTORY"), and the Clerk's certificate after a Law a notice
  ug-guidance-1, za-guidance-1, tz-guidance-1, rw-guidance-1
                     the guidelines, directives, circulars and notices of Uganda's, South Africa's,
                     Tanzania's and Rwanda's regulators: numbered as gh-guidance-1, with the lists inside a
                     section apart from the sections, contents ended by the text that follows them, a
                     covering letter before them, sections numbered in roman numerals, and guidance printed
                     in articles read as rw-law-1 reads them
  za-instrument-1    South Africa's Government, General and Board Notices (regulations, rules, proclamations,
                     bargaining councils' agreements), in English: as za-guidance-1, with the Minister's words
                     the preamble, the Schedule that holds the regulations the body, the regulations an
                     amending notice replaces quoted, "CLAUSE 1 - SCOPE" and "1 Definitions" opening
                     provisions, and a tariff or price notice that numbers nothing one document
  ng-constitution-1  Nigeria's Constitution (NigerianConstitutionBuilder): the promulgating Act a notice, the
                     arrangement, "We the People …", sections in chapters whose Parts restart, the schedules,
                     and the alteration Acts some copies append a notice, never its own sections
  ng-decree-1        Nigeria's decrees of the military governments: as ng-federal-act-2, with "The Federal
                     Military Government hereby decrees as follows" opening the preamble, and "Part I" too
  za-constitution-1  South Africa's Constitution in English: as za-act-1, with its Preamble, Schedules 1A, 6A
                     and 6B, and Schedule 6's Annexures
  ug-constitution-1  Uganda's Constitution as the Law Reform Commission prints it: the preface and the summary of
                     amendments a notice, the arrangements the contents, the Preamble, the National Objectives
                     (part_objectives__para_II), chapters numbered in words (chap_one), Articles (art_8a) and the
                     schedules
  tz-instrument-1    Tanzania's regulations: as Uganda's, with the powers printed above the arrangement and
                     again over the body, and margin notes read in the words after several lost regulations
  ohada-uniform-act-1
                     OHADA Uniform Acts in French, as the Journal officiel prints them: the
                     SOMMAIRE, the Council of Ministers' preamble, PARTIE, LIVRE, TITRE, SOUS-TITRE,
                     CHAPITRE and Section, articles numbered through the Act ("Article 2-1"
                     inserted) and their alinéas, and the signatures
  au-treaty-1        The AU's charters, protocols and conventions, in English, French and Portuguese:
                     the preamble to the enacting words, parts ("PREMIERE PARTIE"), chapters and their
                     sections, articles with their heading after the number or on the next line,
                     numbered paragraphs and lettered items
  ecowas-act-1       ECOWAS's Supplementary Acts in English: as au-treaty-1, with a heading inside an
                     article (a defined term) kept in it, the logo text on every page reported, and
                     the signatures ("H. E. …") a notice
  ecowas-directive-1, ecowas-regulation-1
                     ECOWAS's directives (English, Portuguese) and regulations (English, French), as
                     its legal journal publishes them signed: as ecowas-act-1, closing with the place
                     and date ("DONE IN FREETOWN …", "FAIT À …", "FEITO EM …")
  ci-loi-1           Ivorian laws as the Journal officiel prints them: the issue's front matter, the
                     title with its enacting words, TITRE, CHAPITRE and Section, articles opening with
                     their first alinéa ("Art. 2. — …"), alinéas as OHADA's, and "Fait à …" a notice
                     holding the rest of the issue
  cm-law-1           Cameroonian laws in English ("SECTION 7:", subsections "(1)") and French
                     ("ARTICLE 7.-", numbered paragraphs), the stamp printed on every page reported
  ao-lei-1           Angolan laws as the Diário da República prints them: CAPÍTULO, SECÇÃO, articles
                     ("ARTIGO 3.º") with their heading in brackets, números and alíneas, and "Vista e
                     aprovada …" a notice
  mz-lei-1           Mozambican laws as the Boletim da República prints them: as ao-lei-1, with
                     "ARTIGO 3" unmarked, "Aprovada pela Assembleia da República …" a notice, the
                     annexes after the signatures ("Anexo I"), and the next law in the issue a notice
  cv-lei-1           Cape Verdean laws as the Boletim Oficial prints them: as ao-lei-1, with "Artigo 4.º"
                     opening an article in any unit by its ordinal sign, an amending article's quoted
                     text ("… a seguinte redação:" then «Artigo 2.º […] …») a quotation inside it, never
                     the law's own articles, "Aprovada em …" a notice, the law it amends republished in
                     an annex after the signatures ("REPUBLICAÇÃO") whose divisions and articles restart
                     and are qualified by it (annex_1__art_1), and the next act in the issue a notice
  sn-loi-1, bf-loi-1 Senegalese laws as the Commission de protection des données personnelles publishes
                     them and Burkinabè laws as the Assemblée nationale does: as ci-loi-1, with the
                     first chapter or section numbered in words ("Chapitre premier", "Section
                     première"), "Article 2." or "Article 2 :" above its alinéas, and the closing words
                     ("La présente loi sera exécutée comme loi de l'Etat.", "Ainsi fait et délibéré …")
  rw-law-1           Rwandan laws, orders and the other instruments of the Official Gazette, one
                     language at a time: titles, chapters, divisions (a civil-law "section" groups
                     articles) and articles
  rw-treaty-1        Rwanda's treaties, conventions, protocols, charters and agreements, one language at
                     a time: rw-law-1, with the title, the preamble from its name, the contents to the
                     first heading printed only once, an article's heading on the line after its number,
                     "IN WITNESS WHEREOF" and "EN FOI DE QUOI" with the signatures, and the annexes
                     after them, whose articles restart (annex_i__art_1)
  aa-uemoa-1         The West African monetary union's directives, regulations, instructions, uniform laws,
                     decisions, notices and circulars in French: the SOMMAIRE in lines or a table, LIVRE,
                     PARTIE, TITRE, CHAPITRE, Section and Sous-section, articles with their alinéas, "Fait à
                     …" a notice, and the annexes after it, whose articles restart (annex_i__art_1). A
                     number the articles skip, and a second text after the closing words, are reported; a
                     letter or notice without articles is one document
  aa-cima-1          The insurance conference's regulations and circulars: as aa-uemoa-1, with the articles
                     of the insurance code a regulation replaces quoted, to its own next article
  aa-cemac-1         CEMAC's regulations, directives and additional acts, in French or English: as
                     aa-uemoa-1, with the manual annexed to a regulation and the manual's own annexes
  aa-treaty-1        The monetary union's treaty, convention and statutes and the Bangui Agreement, in French
                     or English: as aa-uemoa-1, with the Agreement's annexes, each a law of its own
  judgment-paragraphs-1
                     Nigerian judgments and rulings: the header, each opinion with its numbered
                     paragraphs (each one a retrieval unit, cited "[2019] NGSC 4 [12]"), and the orders

The Commonwealth families are one builder (ActBuilder) with each family's Drafting: what it prints
otherwise than Nigeria's federal Acts. The article families after OHADA's are one builder
(ArticleBuilder) with each family's ArticleStyle, calibrated on the cloud readings of official texts
(ingestion.calibrate) as reviewers receive them. Each was written from, and calibrated on, whole official texts
of its family; a family whose Acts read exactly as Nigeria's would be mapped to ng-federal-act-1. All
four read a definition however long the scope before its meaning ("‘‘de-identify’’, in relation to …,
means").

There is no default. A document of any other jurisdiction or type has no structure but one node
holding its whole text, and an error that blocks its approval and publication: its layout is
unsupported until rules are written for it from real texts (DAT-05), never read by another's.

Where the reviewer set an indent level it decides a unit's depth; numbering patterns decide only
where no level was set. Locators follow the Akoma Ntoso eId convention of the workbench export
(sec_23__subsec_1__para_a): parts and chapters do not qualify the sections inside them, so a
section keeps its locator if parts are renumbered. Spans are UTF-8 byte offsets over the canonical
text, half-open, covering a node's own leaves and its descendants (DAT-06).

A table with a cell the reviewer marked illegible or unsupported is incomplete, and its node carries
the marks (TXP-02 workbench-units-2). An incomplete operative or schedule table withholds verified
text (OA-text-1, REV-02), so a mark is an error, except in a table inside a notice or the contents,
which is not operative text: there it is a warning.
"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field, replace
from functools import cached_property

from workbench import structure_inventory
from workbench.serialize import Issue, Leaf, Serialized, clean, place
from workbench.store import canonical_json

NG_FEDERAL_ACT = "ng-federal-act-1"
# Nigeria's Acts with several quoted provisions told from the amending Act's own (2026-12-28). No (jurisdiction,
# type) in RULES names it yet: ng-federal-act-1 reads every Nigerian Act as it did, and its approvals stand, until
# the owner decides the cutover (G1).
NG_FEDERAL_ACT_2 = "ng-federal-act-2"
NG_CONSTITUTION = "ng-constitution-1"
NG_DECREE = "ng-decree-1"
EAC_ACT = "eac-act-1"
KE_ACT = "ke-act-1"
ZA_ACT = "za-act-1"
GH_ACT = "gh-act-1"
# Ghana's Acts with the text an amending section quotes held as a quotation (2026-12-18). No (jurisdiction,
# type) in RULES names it yet: gh-act-1 reads every Ghanaian Act as it did, and its approvals stand, until the
# owner decides the cutover (G1: an existing rules id never changes what it reads).
GH_ACT_2 = "gh-act-2"
UG_ACT = "ug-act-1"
UG_INSTRUMENT = "ug-instrument-1"
TZ_INSTRUMENT = "tz-instrument-1"
# Uganda's instruments made under an Act, calibrated on the 154 texts of these kinds in
# collections-2026-12-12-new_ug on 2026-12-14 (one more, on the triage list, is left out).
UG_INSTRUMENT_TYPES = ("regulation", "statutory_instrument", "rules")
GH_INSTRUMENT = "gh-instrument-1"
GH_DECREE = "gh-decree-1"
GH_GUIDANCE = "gh-guidance-1"
# The guidelines, directives, circulars and notices of four countries' regulators, calibrated on the texts of these
# kinds in the collections of 2026-12-12 on 2026-12-16 (176 Ugandan, 104 South African, 29 Tanzanian, 26 Rwandan).
UG_GUIDANCE = "ug-guidance-1"
ZA_GUIDANCE = "za-guidance-1"
UG_CONSTITUTION = "ug-constitution-1"
ZA_INSTRUMENT = "za-instrument-1"
ZA_CONSTITUTION = "za-constitution-1"
TZ_GUIDANCE = "tz-guidance-1"
RW_GUIDANCE = "rw-guidance-1"
GUIDANCE = (UG_GUIDANCE, ZA_GUIDANCE, TZ_GUIDANCE, RW_GUIDANCE)
UG_GUIDANCE_TYPES = ("guideline", "directive", "circular", "regulatory_notice")
ZA_GUIDANCE_TYPES = ("guideline", "directive", "circular", "notice")
TZ_GUIDANCE_TYPES = ("guideline", "rules")
AA_UEMOA = "aa-uemoa-1"
AA_CIMA = "aa-cima-1"
AA_CEMAC = "aa-cemac-1"
AA_TREATY = "aa-treaty-1"
REGIONAL = (AA_UEMOA, AA_CIMA, AA_CEMAC, AA_TREATY)  # read by RegionalBuilder
UEMOA_TYPES = ("directive", "regulation", "instructions", "law", "order", "regulatory_notice", "circular")
OHADA_UNIFORM_ACT = "ohada-uniform-act-1"
RW_LAW = "rw-law-1"
RW_TREATY = "rw-treaty-1"
AU_TREATY = "au-treaty-1"
ECOWAS_ACT = "ecowas-act-1"
ECOWAS_DIRECTIVE = "ecowas-directive-1"
ECOWAS_REGULATION = "ecowas-regulation-1"
CI_LAW = "ci-loi-1"
CM_LAW = "cm-law-1"
AO_LAW = "ao-lei-1"
SN_LAW = "sn-loi-1"
BF_LAW = "bf-loi-1"
MZ_LAW = "mz-lei-1"
CV_LAW = "cv-lei-1"
NG_SUBSIDIARY = "ng-subsidiary-1"
NG_GUIDANCE = "ng-guidance-1"
# Nigeria's guidance with the numbers printed against their heading read too, "5.1.Power Projects" (2026-12-30). No
# (jurisdiction, type) in RULES names it yet: ng-guidance-1 reads every guideline and circular as it did, and its
# approvals stand, until the owner decides the cutover (G1).
NG_GUIDANCE_2 = "ng-guidance-2"
# The earlier rules a new reading only adds to. An approval made under them covers a text the new rules read exactly
# alike, node for node, so a cutover asks again only for the documents it reads differently (2026-12-30).
ADDS_TO = {NG_GUIDANCE_2: frozenset({NG_GUIDANCE})}
JUDGMENT = "judgment-paragraphs-1"
JUDGMENT_TYPES = {"judgment", "ruling"}
# Nigeria's instruments made under an Act (statutory instruments, a regulator's orders, rules of court and
# the SEC's rules, practice directions), and the regulators' guidelines and circulars, which print the same
# way: calibrated on the documents of each kind the collection held on 2026-11-05 (TXP-03).
NG_SUBSIDIARY_TYPES = ("regulation", "order", "rules", "practice_direction")
NG_GUIDANCE_TYPES = ("guideline", "circular")
# Ghana's kinds besides Acts (ingestion.countries.gh.sources.KINDS), calibrated on the 782 texts of these
# kinds in collections-2026-12-07-gh-b on 2026-12-08: no kind without texts there (a practice direction) and
# no compilation (a volume of several laws, parked for the owner) has rules.
GH_INSTRUMENT_TYPES = (
    "legislative_instrument",
    "constitutional_instrument",
    "executive_instrument",
    "regulation",
    "rules",
    "order",
)
GH_GUIDANCE_TYPES = ("directive", "guideline", "circular", "code", "notice")
# The kinds the bound volumes of 1908–1964 hold besides Acts and those above (ingestion.ng_volumes.KINDS): a
# Region's Laws, Ordinances, Proclamations, and the notices, bye-laws, instruments and declarations made under
# them (ng-colonial-1, 2026-11-06).
NG_COLONIAL = "ng-colonial-1"
NG_COLONIAL_TYPES = ("law", "ordinance", "proclamation", "notice", "bye_laws", "instrument", "declaration")
# The kinds of instrument the Rwandan Gazette reader names from the heading that opens each one
# (ingestion.rw_gazette.KIND, CONSTITUTION), and the practice directions printed the same way, whose
# article and division headings rw-law-1 reads. A text whose kind was not recognised ("other") is not among
# them: its reviewer gives its kind first. The treaties Rwanda keeps, read by rw-law-1 until 2026-11-06, are
# read by rw-treaty-1, which adds what a treaty prints and a law does not (TreatyBuilder).
RW_TREATIES = ("agreement", "treaty", "convention", "protocol", "charter")
RW_INSTRUMENTS = (
    "practice_direction",
    "constitution",
    "organic_law",
    "law",
    "decree_law",
    "presidential_order",
    "prime_ministers_order",
    "ministerial_order",
    "regulations",
    "instructions",
    "decree",
    "ordinance",
    "royal_decree",
)
# The rules for each (jurisdiction, document type) written so far (TXP-03), and nothing else.
RULES = {
    ("ng", "act"): NG_FEDERAL_ACT,
    ("ng", "constitution"): NG_CONSTITUTION,
    (
        "ng",
        "constitutional_amendment",
    ): NG_FEDERAL_ACT,  # an alteration Act, read as when it is filed as an Act
    ("ng", "decree"): NG_DECREE,
    ("aa-eac", "act"): EAC_ACT,
    ("ke", "act"): KE_ACT,
    ("za", "act"): ZA_ACT,
    **{("za", kind): ZA_INSTRUMENT for kind in ("regulation", "rules")},
    ("za", "constitution"): ZA_CONSTITUTION,
    ("ug", "constitution"): UG_CONSTITUTION,
    ("za", "constitutional_amendment"): ZA_ACT,  # 31 texts, 2026-12-15
    ("gh", "act"): GH_ACT,
    ("ug", "act"): UG_ACT,
    ("ug", "constitutional_amendment"): UG_ACT,
    **{("ug", kind): UG_INSTRUMENT for kind in UG_INSTRUMENT_TYPES},
    ("tz", "regulation"): TZ_INSTRUMENT,
    **{("aa-uemoa", kind): AA_UEMOA for kind in UEMOA_TYPES},
    **{("aa-uemoa", kind): AA_TREATY for kind in ("treaty", "agreement", "charter")},
    **{("aa-cima", kind): AA_CIMA for kind in ("regulation", "circular")},
    **{("aa-cemac", kind): AA_CEMAC for kind in ("regulation", "directive", "treaty")},
    ("aa-oapi", "agreement"): AA_TREATY,
    ("gh", "decree"): GH_DECREE,
    **{("gh", kind): GH_INSTRUMENT for kind in GH_INSTRUMENT_TYPES},
    **{("gh", kind): GH_GUIDANCE for kind in GH_GUIDANCE_TYPES},
    ("aa-ohada", "uniform_act"): OHADA_UNIFORM_ACT,
    ("aa-ohada", "act"): OHADA_UNIFORM_ACT,  # ohada.org's copies, filed as Acts: 13 texts, 2026-12-15
    ("aa-au", "charter"): AU_TREATY,
    ("aa-au", "protocol"): AU_TREATY,
    ("aa-au", "convention"): AU_TREATY,
    ("aa-ecowas", "supplementary_act"): ECOWAS_ACT,
    ("aa-ecowas", "directive"): ECOWAS_DIRECTIVE,
    ("aa-ecowas", "regulation"): ECOWAS_REGULATION,
    ("ci", "law"): CI_LAW,
    ("cm", "law"): CM_LAW,
    ("ao", "law"): AO_LAW,
    ("sn", "law"): SN_LAW,
    ("bf", "law"): BF_LAW,
    ("mz", "law"): MZ_LAW,
    ("cv", "law"): CV_LAW,
    **{("ng", kind): JUDGMENT for kind in JUDGMENT_TYPES},
    **{("ng", kind): NG_SUBSIDIARY for kind in NG_SUBSIDIARY_TYPES},
    **{("ng", kind): NG_GUIDANCE for kind in NG_GUIDANCE_TYPES},
    **{("ng", kind): NG_COLONIAL for kind in NG_COLONIAL_TYPES},
    **{("rw", kind): RW_LAW for kind in RW_INSTRUMENTS},
    **{("ug", kind): UG_GUIDANCE for kind in UG_GUIDANCE_TYPES},
    **{("za", kind): ZA_GUIDANCE for kind in ZA_GUIDANCE_TYPES},
    **{("tz", kind): TZ_GUIDANCE for kind in TZ_GUIDANCE_TYPES},
    ("rw", "guideline"): RW_GUIDANCE,
    ("rw", "directive"): RW_LAW,  # the National Bank's, in articles: 37 texts, 2026-12-15
    **{("rw", kind): RW_TREATY for kind in RW_TREATIES},
}
NO_RULES = "no_structure_rules"
NOT_OPERATIVE = ("notice", "contents")  # a marked cell in a table inside one does not stop approval

# --- Nigerian federal Acts ---------------------------------------------------------------------------

# A section's number, before a space or before a dash, as the Gazette prints a section of several subsections
# ("3.—(1) A person …"): without the dash, every such section was read into the one before it (ng-isa-2025).
SECTION = re.compile(
    r"^(\d{1,3}[A-Z]{0,2})\.(?=\s|$|[—–-])\s*(?:[—–-]\s*)?(?:(\((\d{1,3}[A-Z]?)\))(?=\s|$))?"
)
SUBSECTION = re.compile(r"^\((\d{1,3}[A-Z]?)\)(?=\s|$)")
LETTER = re.compile(r"^\(([a-z]{1,2})\)(?=\s|$)")
ROMAN = re.compile(r"^\((x{0,3}(?:ix|iv|v?i{0,3}))\)(?=\s|$)")
# "ii. its affiliates" (Drafting.dotted_romans) and "B. Application for Licence" (Drafting.lettered_parts).
DOTTED_ROMAN = re.compile(r"^(x{0,3}(?:ix|iv|v?i{0,3}))\.(?=\s|$)")
LETTERED_PART = re.compile(r"^([A-Z])\.\s+(\S.*)$", re.S)
# "1) A person who …": a provision under a lettered heading (Drafting.lettered_parts), never elsewhere.
PAREN_SECTION = re.compile(r"^(\d{1,3}[A-Z]{0,2})\)(?=\s)\s*(?:(\((\d{1,3}[A-Z]?)\))(?=\s|$))?")
# A section's number printed without its period (Drafting.bare_numbers), as some Nigerian compilations print every
# section ("1 (1) There is established …", "2 The Commission …", "38 (1). No persons …") or a few ("148—(1) …",
# "102 A House of Assembly …"): a dash and its first subsection, a first subsection, or a word in capitals follow
# it, never a tab (a table's row) and never nothing (a page number). It opens a section only where it is the one
# expected next (ActBuilder.bare_section).
BARE_SECTION = re.compile(
    r"^(\d{1,3}[A-Z]{0,2})(?=[—–]\s*\(\d|[ ]+\(\d{1,3}[A-Z]?\)\.?\s|[ ]+[A-Z])"
    r"\s*(?:[—–]\s*)?(?:(\((\d{1,3}[A-Z]?)\))\.?(?=\s|$))?"
)
# A section's number printed with a hyphen or a colon where the Gazette prints a full stop or a dash
# (Drafting.listed_numbers): "12-(1) No insurer …", "9--(1)", "1 – (1) There is …", "2 - (1) The Council …",
# "15 - A certificate …", "18: (1) Where …", "33.: Notwithstanding …". Before a word, a hyphen has a space on each side
# and a colon one after it, so that "3-Month", "12-15" and "2:A" are none. It opens a section only where the contents
# list it and it is the next they list (ActBuilder.listed_section).
LISTED_SECTION = re.compile(
    r"^(\d{1,3}[A-Z]{0,2})"
    r"(?:\s*[-—–]{1,4}\s*(?=\(\d{1,3}[A-Z]?\)\.?(?:\s|$))"  # "12-(1) ", "2 - (1). "
    r"|\s+[-—–]{1,4}\s+(?=[A-Z])"  # "15 - A certificate"
    r"|\.?:\s*(?=\(\d{1,3}[A-Z]?\)\.?(?:\s|$))"  # "18: (1) "
    r"|\.?:\s+(?=[A-Z]))"  # "33.: Notwithstanding"
    r"(?:(\((\d{1,3}[A-Z]?)\))\.?(?=\s|$))?"
)
# A contents line whose number lost its full stop ("23 Repeal, etc. of 2003 No. 7."): it lists section 23 for
# LISTED_SECTION alone, and makes no contents entry.
BARE_ENTRY = re.compile(
    r"^(\d{1,3}[A-Z]{0,2})[ ]+(?=[A-Z])"
    r"(?!(?:January|February|March|April|May|June|July|August|September|October|November|December),?[ ]+\d{4})"
)
# A line that opens with a printed number of any common style: "1.", "1)", "(1)", "(a)", "1.1", "A.", "i.".
PRINTED_NUMBER = re.compile(r"^(?:\d{1,3}(?:\.\d{1,3})*[.)]?|\(\w{1,4}\)|[A-Z]\.|[ivx]{1,4}\.)(?=\s|[—–])")
PART = re.compile(r"^PART\s+([IVXLC]+|\d+)\b\s*[—–:.-]?\s*(.*)$", re.S)
CHAPTER = re.compile(r"^CHAPTER\s+([IVXLC]+|\d+)\b\s*[—–:.-]?\s*(.*)$", re.S)
# The Act's chapter in the Laws of the Federation, printed under its title ("SUPREME COURT ACT", "CHAPTER 424",
# "LAWS OF THE FEDERATION OF NIGERIA 1990"): a line of the title, never a chapter of the Act, which would open the
# body before its arrangement of sections and read their list as sections.
LFN_CHAPTER = re.compile(r"^(?:CHAPTER|CAP\.?)\s+[A-Z]?\d{1,3}[A-Z]?$", re.I)
LFN = re.compile(r"^laws\s+of\s+the\s+federation\s+of\s+nigeria\b", re.I)
# An amending provision's words before the text it substitutes, inserts or adds, quoted next: "… there shall be
# substituted the following section:-", "… replaced by the following :-", "… is substituted for a new "Sixth
# Schedule"—". The quoted text is the provision's words (sec_2__quot_1), never the amending law's own sections or
# schedules (ng-er-law-7-1954's quoted "1. This Law may be cited …" was published as sec_1_2). A list after "as
# follows:—" is not a quotation.
AMENDS_WITH = re.compile(
    r"\b(?:substitut|insert|replac|add|alter)\w*\b.{0,240}?"
    r"(?:\bthe\s+following(?:\s+new)?(?:\s+(?:(?:sub-?)?sections?|paragraphs?|definitions?|schedules?)(?:\s*\(\w{1,4}\))?)?"
    r"|\ba\s+new\b[^.:;—–]{0,80}?)\s*[.:;]?\s*[-—–]*\s*$",
    re.I | re.S,
)
# The National Assembly's words now: "by substituting for paragraphs (d) - (h) new paragraphs "(d)"-"(j)" —", "…
# new subsections "(6)" — "(8)" —", with no "the following" and no "a" before several.
NG_AMENDS = re.compile(
    AMENDS_WITH.pattern
    + r"|\b(?:substitut|insert|replac|add)\w*\b.{0,240}?\bnew\s+(?:sub-?)?(?:sections|paragraphs|items|definitions|schedules)"
    r"\b[^.:;]{0,80}?\s*[.:;]?\s*[-—–]*\s*$",
    re.I | re.S,
)
# The amending section's own next clause: "(b) by substituting for …", "(c) in subsection (4), by inserting …".
NG_CLAUSE = re.compile(
    r"^\(\w{1,4}\)\s*(?:in\s+[^;:]{1,80}?,?\s+)?by\s+(?:substitut|insert|delet|replac|add|renumber)ing\b",
    re.I,
)
# A quotation's last line, where the amending section goes on to its next clause ("… to this Act"; and") or the
# next section's margin note was read onto its end ("… to a later date." Citation.").
NG_QUOTED_ENDS = re.compile(
    r"(?:[»\"”]\s*[.;,]?\s*(?:(?:and|or)\s*)?|[.;]\s*[\"”]\s+(?:Short\s+title|Citation|Interpretation|Commencement)\b[^\"“”.;:]{0,40}\.?\s*)$"
)
OPENING_MARKS = ('"', "“", "‘", "'", "«")
# A closing single mark at a line's end, a double one or a full stop after it: "1963.'", "operation.'"", "Act';".
SINGLE_QUOTATION_ENDS = re.compile(r"['’][\"”]?\s*[.;,]?\s*$")
# A quotation's closing mark inside a unit, after the quoted sentence's stop, and the words that follow it:
# "… Mampong Ashanti.". Section 42—Transitional provisions …", "… the Circuit Court.". Date of Gazette …".
CLOSES_INSIDE = re.compile(r"[.;,:]\s*[\"”]\s*[.;,]?\s+(?P<after>[^\"“”]+)$", re.S)
DOUBLE_MARKS = re.compile(r'["“”]')
SCHEDULES = re.compile(r"^SCHEDULES\s*$", re.I)
ORDINALS = ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth").split()
SCHEDULE = re.compile(
    r"^(?:(" + "|".join(ORDINALS) + r")\s+schedule|schedule(?:\s+([ivxlc]+|\d+))?)\b(?!\s+to\s+the\b)", re.I
)
# "ARRANGMENT OF SECTIONS", as the Customs and Excise Management (Amendment) Act, 2003 prints it, opens them too.
CONTENTS = re.compile(
    r"^(?:arrange?ment\s+of\s+(?:sections|clauses|articles|paragraphs)|table\s+of\s+contents)\b", re.I
)
PREAMBLE = re.compile(r"^(?:a\s+bill\b|an?\s+act\s+(?:to|for)\b|(?:be\s+it\s+)?enacted\b)", re.I)
# The Constitution's preamble, "We the People of the Federal Republic of Nigeria :", whose next paragraph ends with
# its enacting words ("… DO HEREBY MAKE, ENACT AND GIVE TO OURSELVES the following Constitution :"): without it,
# the contents ran on into the body and took CHAPTER I as theirs (ng-constitution-1999).
NG_PREAMBLE = re.compile(
    r"^(?:a\s+bill\b|an?\s+act\s+(?:to|for)\b|(?:be\s+it\s+)?enacted\b|we\s+the\s+people\b)", re.I
)
MEMORANDUM = re.compile(r"^explanatory\s+memorandum\b", re.I)
CERTIFICATE = re.compile(r"^I,?\s+certify\b", re.I)
# A quoted term, then (perhaps after a few words: "for the time being") what it means.
DEFINITION = re.compile(
    r"^[“\"‘']([^”\"’']{1,120})[”\"’']\s+(?:[^\s.;:]+\s+){0,5}?(?:means|includes|has|shall\s+have|refers)\b"
)
NUMBERED = re.compile(r"^(?:\d{1,3}[A-Z]{0,2}\.|\(\w{1,5}\))(?=\s|$|[—–])")

SECTION_DEPTH, SUBSECTION_DEPTH, DEFINITION_DEPTH, PARAGRAPH_DEPTH, SUBPARAGRAPH_DEPTH = 0, 1, 1.5, 2, 3
BODY_KINDS = {0: "section", 1: "subsection", 2: "paragraph", 3: "subparagraph"}
BODY_TOKENS = {"section": "sec", "subsection": "subsec", "paragraph": "para", "subparagraph": "subpara"}


@dataclass(frozen=True)
class Drafting:
    """What a family of Commonwealth Acts prints otherwise than Nigeria's federal Acts; the defaults
    are ng-federal-act-1's own."""

    preamble: re.Pattern = PREAMBLE  # the long title or enacting words, which open the preamble
    contents: re.Pattern = CONTENTS
    part: re.Pattern = PART
    definition: re.Pattern = DEFINITION
    notices: tuple[re.Pattern, ...] = (MEMORANDUM,)  # front matter that opens a notice
    certificate: re.Pattern | None = CERTIFICATE  # after the body, opens a notice
    # A masthead whose lines each open with its words ("STATUTORY INSTRUMENTS SUPPLEMENT", then "STATUTORY
    # INSTRUMENTS SUPPLEMENT to The Uganda Gazette …"): on one page they are one notice.
    masthead: re.Pattern | None = None
    # The signer's name and the office on the line under it, which close the text as `certificate` does.
    signed_lines: tuple[re.Pattern, re.Pattern] | None = None
    # The Act's title, wherever it is printed before the body ("THE DATA PROTECTION ACT", on a
    # gazette's cover or again before the long title); without it, the first heading is the title.
    title: re.Pattern | None = None
    # A heading just before a section is that section's heading, as a margin note is (South Africa,
    # Ghana); otherwise it is a cross-heading.
    headings_above: bool = False
    # Parts restart in each chapter, so the chapter qualifies them: chap_3__part_A (South Africa).
    parts_in_chapters: bool = False
    # The contents follow the enacting words, and end where a chapter or part they list is printed
    # again (South Africa).
    contents_after_preamble: bool = False
    # The text an amending provision quotes ("… substituted the following section:-") is the provision's words, a
    # quotation, to its closing mark (AMENDS_WITH). Calibrated on Nigeria's Acts and colonial laws only: in
    # decimal-numbered guidance no section number ends an unclosed one (a Ghanaian guideline lost its last five).
    quotations: bool = False
    # What those words are, where a family's amendments are worded otherwise than Nigeria's and Uganda's.
    amends: re.Pattern = AMENDS_WITH
    # The amending provision's own next clause, which ends a quotation whose closing mark was not printed.
    clause: re.Pattern | None = None
    # A quotation's last line.
    quoted_ends: re.Pattern = re.compile(r"[»\"”]\s*[.;,]?\s*$")
    # A quotation that opened with a single mark ends at a line closing with one ("… the Rent Act, 1963.'",
    # "… operation.'""), as Ghana's Acts quote: otherwise it would run on to the next section that follows
    # (gh-act-220-1963-rev's section 7).
    single_marks: bool = False
    # A provision's number printed after a word and before its heading, a dash between ("Section 1—Application",
    # "Regulation 4—Nomination of Candidates."), as Ghana's re-typeset texts print them: it opens that provision.
    worded: re.Pattern | None = None
    # Enacting words after which the next heading opens the body, though it is no part or section
    # (Ghana: "PASSED by Parliament …", then the first group heading).
    enacting: re.Pattern | None = None
    # A schedule's line of the sections it serves, printed under its name ("SECOND SCHEDULE" then
    # "(ss. 18, 19, and 20.)"): held by the schedule, whose heading is the line after it.
    reference: re.Pattern | None = None
    # The number that opens a section, and a schedule's name (Nigeria's subsidiary instruments: "3.—(1) …",
    # "Appendix 1").
    section: re.Pattern = SECTION
    schedule: re.Pattern = SCHEDULE
    # A heading that prints a provision's number opens that provision, the words after the number its
    # heading ("1. Purpose"); otherwise every heading is a cross-heading.
    numbered_headings: bool = False
    # Decimal numbers open provisions nested by their number, "19.6.1" within "19.6", each cited by its
    # own number (DECIMAL).
    decimal: bool = False
    # Such a number opens its provision printed against its heading too, "5.1.Power Projects" (DECIMAL_UNSPACED).
    decimal_unspaced: bool = False
    # Parts whose provisions restart their numbering, so that the part qualifies them: a rules of court's
    # Orders ("ORDER 5", order_5__sec_1).
    restarting: re.Pattern | None = None
    # The contents end where the text prints again a provision, part or chapter they list.
    contents_end_on_repeat: bool = False
    # Where they end so, a line repeating the number of a section among the last this many entries is the next
    # entry, not the body: the reading restored a number twice ("49. Investment in …", "49. Investment in warrants
    # …", "38. 39. 40. Key features statement"), and the body opens with one of the first entries listed, never
    # these (Uganda's instruments). A repeat of one of the first three entries always ends them. 0: any repeat.
    recent_repeat_continues: int = 0
    # Contents whose heading the reading lost: where the title is printed twice and the lines between are short
    # numbered entries, with no contents heading or enabling words among them, those lines are the contents
    # (Uganda's instruments print the arrangement under the title, then the title again over the preamble).
    unheaded_contents: bool = False
    # A schedule named after the closing words is the instrument's own (an order's appendices after its
    # date), not the notice they open.
    schedules_after_close: bool = False
    # The heading over all the schedules, before the first one's name: today's SCHEDULES, or Uganda's
    # "SCHEDULES." with its full stop.
    schedules_heading: re.Pattern = SCHEDULES
    # A schedule's line of the provisions it serves is read in any unit, not only a heading or a centred
    # line ("(Regulation 8)").
    reference_any_unit: bool = False
    # A heading in the body printing the instrument's title, or the open part's heading on a later page, is
    # a running head the reading kept: the open provision holds it and goes on.
    running_heads: bool = False
    # What is printed before the contents is front matter, a part's heading too, where the contents come
    # before any provision (each Part of the civil aviation regulations prints its heading, "PART 19—…", above them).
    front_until_contents: bool = False
    # A margin note the reading left in a provision's words before its number opens that provision, with a
    # warning, where the number is the one expected next (margin_note, ActBuilder.next_numbered).
    margin_words: bool = False
    # How many numbers after the last section a margin note in the words may open one: more where most notes are
    # read so and sections between them are lost to tables (Tanzania). None: AHEAD, as for any lost number.
    margin_words_ahead: int | None = None
    # A schedule's title may follow its name on the same line ("Appendix 1: Vasket Tariffs").
    schedule_titles_inline: bool = False
    # A long paragraph opening with a decimal number ends the contents, as a long numbered section does, and
    # contents printed as a table end at the first numbered line after it: such contents list nothing the
    # body can repeat (Ghana's guidelines).
    long_decimal_ends_contents: bool = False
    # A heading lettered "A. Eligibility" opens a part, and the provisions under it restart their numbering, so
    # the part qualifies them: part_B__sec_2 (a Bank of Ghana directive's "B. Application for Licence", then "1)").
    lettered_parts: bool = False
    # Items numbered "i.", "ii." as well as "(i)", "(ii)" (the same directive's lists under "(d)").
    dotted_romans: bool = False
    # A section's number printed without its period opens that section where it is the one expected next and
    # its line is not indented (BARE_SECTION): calibrated on Nigeria's federal Acts only.
    bare_numbers: bool = False
    # A section's number printed with a hyphen or a colon opens that section where the contents list it, it is the next
    # they list and its line is not indented (LISTED_SECTION); one the contents list that is never opened, or that is
    # numbered again after such a line opened it, is an error.
    listed_numbers: bool = False
    # The line above or below the title that prints the Act's chapter in a revised edition, and the line that must
    # follow it: then it is a line of the title, never a chapter of the Act (Nigeria's "CHAPTER 424" above "LAWS OF
    # THE FEDERATION OF NIGERIA 1990"; Uganda's "CHAPTER 350" above "THE ACCESS TO ROADS ACT.").
    title_chapter: re.Pattern = LFN_CHAPTER
    title_chapter_follows: re.Pattern = LFN
    # A numbered contents line long enough to be a section's words (over 150 characters) ends the contents. Off
    # where the contents print long entries of their own (Uganda's "76. Tenure of office of Lord Mayor, …"): its
    # contents end at the long title or the title printed again.
    long_entry_ends_contents: bool = True
    # Its sections are numbered through without a gap, so a number skipped is one the reading lost or joined to
    # another section: warned of (Nigeria's Constitution and decrees).
    unbroken: bool = False
    # A section printed with its first subsection's number ("1. (1) This Act may be cited …") ends the contents,
    # which list sections by number and heading only (Uganda's Acts that print no long title).
    subsection_ends_contents: bool = False
    # A line naming a schedule and nothing else but the sections that refer to it opens that schedule wherever
    # it is read, a plain paragraph included (Uganda's "Schedule. s. 2.", "SCHEDULE 2 Section 6"). None: only
    # a heading or centred line names one (schedule_named).
    schedule_line: re.Pattern | None = None
    # The sections the first schedule serves, printed under the schedules heading before its name ("SCHEDULES",
    # "Section 1", "FIRST SCHEDULE"): held with that heading, not text outside any schedule.
    schedule_reference: re.Pattern | None = None
    # A heading printing the open section's number a few lines after the section opened without one, "4. (a) by
    # inserting …" then "4. Amendment of section 55": the reading put the heading after the first words, and it
    # is that section's heading, not section 4 again (Uganda).
    late_headings: bool = False
    # A schedule's name with "continued" at the head of its next page ("SCHEDULE—continued"): the open schedule
    # goes on through it, as through a running head. None: it opens the schedule again (sch_1_2).
    schedule_continued: re.Pattern | None = None
    # Amending words whose quotation opens on the same line, "… the following— “(4) Where a person …", up to its
    # opening mark: where the line leaves the mark open, the lines after it are the quotation's. None: a quotation
    # opens only after a line ending with its introducing words (AMENDS_WITH).
    amends_inline: re.Pattern | None = None
    # How firmly a quotation is told from the Act's own words (gh-act-2, after Codex's review of 2026-12-18):
    # - a quoted provision numbered with a letter ("2A.", "11B.") never ends the quotation as the amending Act's
    #   own next section: an amending Act numbers its own sections 1, 2, 3 (gh-act-918-2016's inserted 2A);
    # - a quotation that opened without a mark needs a closing mark ahead of the Act's own next section, else the
    #   lines after "… by the addition of the following:" are a list of the Act's own, not quoted text;
    # - a closing mark inside a unit, with a provision's opening or the Gazette date after it ("… Mampong
    #   Ashanti.". Section 42—Transitional provisions (1) Until …"), ends the quotation there, and the unit is
    #   reported: the words after the mark are the Act's own, and the reading has to part them.
    # False: a quotation is opened and closed as Nigeria's and Uganda's are.
    quoted_strictly: bool = False
    # A line opening the notes printed after the Act's last provision, read as a notice after the text as the
    # certificate is (Uganda's "Cross References" and "History: Act 2/1969; …"). None: there are none.
    endnotes: re.Pattern | None = None
    # A text that numbers no section is one section: the first heading after the long title is its heading
    # (Uganda's single-section amending Acts: "Amendment of Judicature Act, Cap. 13", unnumbered).
    lone_section: bool = False
    # "(i)", "(v)" and "(x)" are told apart as letters or roman numerals by the items around them too (roman_items):
    # "(h) … including—" then "(i)", "(ii)", then the letter "(i)" and "(j)". False: "(i)" after "(h)" is a letter.
    romans_by_neighbours: bool = False
    # A text in which no section was found is an error, not a text without provisions (G5): for families whose
    # texts always print them.
    provisions_required: bool = False
    # The languages the family is calibrated in (G12); a text in another is refused, not misread. None reads any.
    languages: tuple[str, ...] | None = None


# An Act's title as printed above its long title or on the gazette's cover: "THE DATA PROTECTION ACT",
# "THE EAST AFRICAN COMMUNITY ONE STOP BORDER POSTS ACT, 2016"; never "The Data Protection Act, 2019 901"
# (a cover's list of contents).
ACT_TITLE = re.compile(r"^the\s+.+\bact(?:,?\s+\d{4})?$", re.I | re.S)
# A definition as the East African, Kenyan, South African and Ghanaian Acts print them: Nigeria's, with
# the term in ‘‘ ’’ too, "mean" after two terms ("“approved place of loading” and “approved place of
# unloading” mean"), and a term's scope before its meaning however long ("‘‘de-identify’’, in relation to
# personal information of a data subject, means", "“owner” in respect of—" before its paragraphs).
DEFINES = (  # what follows the term
    r"(?:\s+(?:[^\s.;:]+\s+){0,5}?(?:means?|includes?|has|shall\s+have|refers)\b"
    r"|[^;]{0,120}?\bin\s+(?:relation\s+to|respect\s+of)\b[^;]{0,200}?(?:\b(?:means?|includes?)\b|[—–]$))"
)
DEFINITIONS = re.compile(r"^(?:‘‘|''|[“\"‘'])([^”\"’']{1,120})(?:’’|''|[”\"’'])" + DEFINES)
NG = Drafting(quotations=True, preamble=NG_PREAMBLE, bare_numbers=True)
# ng-federal-act-2: ng-federal-act-1 with what the National Assembly's newer amending Acts quote held as quotations.
NG_2 = replace(NG, amends=NG_AMENDS, clause=NG_CLAUSE, quoted_ends=NG_QUOTED_ENDS)
# A Part's heading as the Constitution and the decrees print it, "PART I" or "Part I", alone on its line or before a
# dash and its title: never a reference ("Part I First Schedule.", "Part I, Item 56 of …").
NG_PART = re.compile(
    r"^(?:PART|Part(?=\s+(?:[IVXLC]+|\d+)\.?\s*(?:$|[—–-]\s*[A-Z])))\s+([IVXLC]+|\d+)\b\s*[—–:.-]*\s*(.*)$",
    re.S,
)
# Nigeria's decrees (ng-decree-1), tried on the National Insurance Commission Decree 1997 on 2026-12-29. Without
# their enacting words the arrangement ran on and took section 1 as an entry.
NG_DECREE_DRAFTING = replace(
    NG_2,
    preamble=re.compile(
        NG_PREAMBLE.pattern
        + r"|^(?:.{0,40}\b)?the\s+federal\s+military\s+government\b.{0,60}\bhereby\s+decrees\b",
        re.I | re.S,
    ),
    part=NG_PART,
    unbroken=True,
)
# Nigeria's Constitution (ng-constitution-1), tried on its two official printings on 2026-12-29.
NG_CONSTITUTION_DRAFTING = replace(
    NG,
    part=NG_PART,
    parts_in_chapters=True,
    quotations=False,
    reference=re.compile(r"^Sections?\s+\d", re.I),  # "Section 4" under "SECOND SCHEDULE"
    reference_any_unit=True,
    provisions_required=True,
    margin_words=True,  # "Legislative powers 4.—(1) …", as the 1999 Gazette's scan is read
    unbroken=True,
)
# Where another instrument begins after its schedules: the cover of a Gazette, or an alteration Act's title.
NG_APPENDED = re.compile(
    r"^(?:Extraordinary\b|(?:Federal\s+Republic\s+of\s+Nigeria\s+)?Official\s+Gazette\b"
    r"|CONSTITUTION\s+OF\s+THE\s+FEDERAL\s+REPUBLIC\s+OF\s+NIGERIA\b.{0,40}\bALTERATION\b)",
    re.I | re.S,
)
EAC = Drafting(
    preamble=re.compile(
        r"^(?:a\s+bill\b|an?\s+act\s+(?:of\s+the\s+community\s+)?(?:to|for)\b|(?:be\s+it\s+)?enacted\b)", re.I
    ),
    # "PART A—PROHIBITED GOODS" in a schedule
    part=re.compile(r"^PART\s+([IVXLC]+|\d+|[A-Z])\b\s*[—–:.-]?\s*(.*)$", re.S),
    definition=DEFINITIONS,
    title=ACT_TITLE,
    reference=re.compile(r"^\(ss?\.\s.*\)$"),
)
KE = Drafting(
    preamble=re.compile(
        r"^(?:a\s+bill\b|an?\s+act\s+(?:of\s+parliament\s+)?(?:to|for)\b|(?:be\s+it\s+)?enacted\b)", re.I
    ),
    definition=DEFINITIONS,
    title=ACT_TITLE,
)
ZA = Drafting(
    # "ACT" above the long title ("To promote …"), or older Acts' "BE IT ENACTED by the Parliament …".
    preamble=re.compile(r"^(?:ACT$|(?i:be\s+it\s+enacted)\b)"),
    contents=re.compile(
        r"^(?:contents\s+of\s+act|arrangement\s+of\s+sections|table\s+of\s+contents)\b", re.I
    ),
    part=re.compile(r"^(?:PART|Part)\s+([IVXLC]+|\d+|[A-Z])\b\s*[—–:.-]?\s*(.*)$", re.S),
    definition=DEFINITIONS,
    # gov.za's note on the languages it publishes; the Government Gazette's front page, with the
    # Presidency's notice of assent; the gazette's explanatory note on brackets and underlining.
    notices=(
        re.compile(r"^please\s+note\s+that\s+most\s+acts\b", re.I),
        re.compile(r"^government\s+gazette$", re.I),
        re.compile(r"^general\s+explanatory\s+note\b", re.I),
    ),
    certificate=None,
    headings_above=True,
    parts_in_chapters=True,
    contents_after_preamble=True,
)
# "Section 1—Application", "Regulation 2—Appointing Authority.", "Rule 15—Notice by Respondent …": never "Section
# 61 of Act 815 amended", a margin note, nor "Section 1: Title", a directive's heading. Without it, the 208 Acts
# printed so (Act 947) had no sections and an empty Contents.
GH_WORDED = re.compile(r"^(?:Section|Regulation|Rule)\s+(\d{1,3}[A-Z]{0,2})\s*[—–]\s*(\S.*)$", re.S)
# A Ghanaian amending section's words before the text it quotes: "… is amended by the substitution for section 3,
# of" then “Rate of the tax / 3. The rate …”.", "… by the insertion after section 30 of", "… by the insertion of a
# new subsection (1A) as follows:", "… by the substitution for section 4 (a) (i) of the following—". The quoted
# "3." is the provision's words, never the Act's own section 3 (gh-act-998-2019 had two sections 3 and a section 5
# it never enacted). Only an amendment's own words: Nigeria's AMENDS_WITH also takes "… substitute … a new finding
# of guilty … if—" and "… in addition to the following:", which in Ghana's Acts open lists, not quotations.
GH_AMENDS = re.compile(
    r"\bamended\b[^.]{0,240}?\bby\s+(?:the\s+)?(?:substitution|insertion|addition|replacement)\b[^.]{0,240}?"
    r"(?:,?\s+of|\bas\s+follows\s*:|\bthe\s+following\b[^.:;—–]{0,60}?\s*[.:;]?\s*[-—–]*)\s*$",
    re.I | re.S,
)
# gh-act-2's: those words, or any line that says the enactment is amended by a substitution, insertion, addition or
# replacement and runs on to its end as one sentence: "… by the insertion after section 37 of a new section 37A"
# (gh-act-842-2012), "… by the insertion of a Schedule", "… after section 95 of section 95A." (gh-act-849-2012). What tells quoted text from the Act's own is then the
# line after it (Drafting.quoted_strictly): it opens with a quotation mark, or, after a colon or a dash, a closing
# mark follows before the Act's next section. "… by the addition of the following:" before a list of the Act's own
# opens nothing, nor does "… a new section 57." before the Act's own words.
GH_AMENDS_2 = re.compile(
    GH_AMENDS.pattern
    + r"|\bamended\b[^.]{0,240}?\bby\s+(?:the\s+)?(?:substitution|insertion|addition|replacement)\b[^.]{0,240}"
    r"\.?\s*$",
    re.I | re.S,
)
# A line naming a schedule that is an amending section's heading, printed above it: "Second Schedule to Act 915
# amended" above "2. The principal enactment is amended in the Second Schedule by …" (gh-act-1086-2022), "First
# Schedule inserted" (gh-act-1136-2025). gh-act-1 opens a schedule there, and the Act's own sections from it on
# are read as that schedule's paragraphs.
GH_SCHEDULE_2 = re.compile(
    r"^(?!(?:(?:" + "|".join(ORDINALS) + r")\s+)?schedules?(?:\s+(?:to|of)\s+[^.]{0,60}?)?"
    r"\s+(?:amended|inserted|substituted|repealed|revoked)\.?\s*$)" + SCHEDULE.pattern[1:],
    re.I,
)
GH = Drafting(
    worded=GH_WORDED,
    definition=DEFINITIONS,
    certificate=re.compile(r"^date\s+of\s+gazette\s+notification\b", re.I),
    headings_above=True,
    enacting=re.compile(r"^passed\s+by\s+parliament\b", re.I),
)
# The same words with the quotation's opening mark after them on the line, or at its end: "… by the insertion
# after section 2, of "Application of Fiscal Responsibility Rules" (gh-act-1136-2025), "… by the substitution for
# subsection (2) of "(2) Without limiting subsection (1), the Bank shall" (gh-act-918-2016), "… by the
# substitution for section 25, of" with “ on the line's last row (gh-act-1045-2020-5e4f3d27), "… by the insertion
# after section 69A of section 69 B:" then "Unlawful use of human parts on its last row (gh-act-849-2012).
GH_AMENDS_INLINE = re.compile(
    r"\bamended\b[^.“\"]{0,240}?\bby\s+(?:the\s+)?(?:substitution|insertion|addition|replacement)\b"
    r"[^.“\"]{0,240}?(?:,?\s+of|\bas\s+follows\s*:|\bthe\s+following\b[^.:;—–“\"]{0,60}?\s*[.:;]?\s*[-—–]*"
    r"|\bsections?\s+\d{1,3}\s?[A-Z]{0,2}(?:\s+(?:and|to)\s+\d{1,3}\s?[A-Z]{0,2})?\s*[:.]?)"
    r"\s*[“\"]",
    re.I | re.S,
)
# gh-act-2: gh-act-1 with the text an amending section quotes held as a quotation of that section, as Nigeria's
# and Uganda's Acts are read. Instruments, decrees and guidance keep gh-act-1's reading (in decimal-numbered
# guidance an unclosed quotation took the last sections).
GH_2 = replace(
    GH,
    quotations=True,
    amends=GH_AMENDS_2,
    amends_inline=GH_AMENDS_INLINE,
    schedule=GH_SCHEDULE_2,
    single_marks=True,
    quoted_strictly=True,
)

# Uganda's Acts (ug-act-1), calibrated on the 426 Acts and constitutional amendments in
# collections-2026-12-12-new_ug on 2026-12-14. The title may end with a period ("THE ANTI CORRUPTION ACT, 2009.")
# and, in the revised edition, follows the Act's chapter ("CHAPTER 350" above "THE ACCESS TO ROADS ACT.").
UG_TITLE = re.compile(r"^the\s+.+\bact(?:,?\s+\d{4})?\.?$", re.I | re.S)
# "I SIGNIFY my assent to the bill.", "I HEREBY SIGNIFY my Assent", under "FOR GOD AND MY COUNTRY" in one unit.
UG_ASSENT = re.compile(
    r"^(?:FOR\s+GOD\s+AND\s+MY\s+COUNTRY\b.*?)?I\s+(?:HEREBY\s+)?SIGNIFY\s+my\s+assent\b", re.I | re.S
)
# The Parliamentary Library's receipt stamp on the cover: "PARLIAMENTARY LIBRARY P. O. BOX 7178, KAMPALA ★ …".
UG_LIBRARY = re.compile(r"^(?:THE\s+REPUBLIC\s+OF\s+UGANDA\s+)?PARLIAMENT(?:ARY)?\s+LIBRARY\b", re.I)
# The Clerk's certificate, and the printer's "This printed impression has been carefully compared …".
UG_CERTIFICATE = re.compile(
    r"^(?:I,?\s+certify\b|(?:FOR\s+GOD\s+AND\s+MY\s+COUNTRY\b.*?)?This\s+printed\s+impression\b)", re.I | re.S
)
# A schedule named with the sections it serves, read as a plain paragraph: "Schedule. s. 2.", "Schedule. ss. 3, 8,
# 9(6).", "SCHEDULE 2 Section 6", "FIRST SCHEDULE".
UG_SCHEDULE_LINE = re.compile(
    r"^(?:(?:" + "|".join(ORDINALS) + r")\s+)?schedule(?:\s+(?:[ivxlc]+|\d+))?\s*[.:]?\s*"
    r"(?:(?:ss?\.|sections?)\s*\d+[A-Z]?(?:\s*(?:,|and|\(\d+\))\s*\d*[A-Z]?)*\.?)?\s*$",
    re.I,
)
# The revised edition's notes after the last section or schedule: "Cross References" and the laws it lists,
# "History: Act 2/1969; S.I. 100/1969." Where the schedules follow them, the schedules are the Act's own.
UG_ENDNOTES = re.compile(r"^(?:cross\s+references?\b|history\s*:)", re.I)
# "PART II—WATER RESOURCES", and in the revised edition "Part II: Water Resources." in mixed case, then only with
# its separator ("Part II of the First Schedule is amended" is words).
UG_PART = re.compile(
    r"^(?=PART\b|Part\s+(?:[IVXLC]+|\d+)\s*[—–:.-])(?:PART|Part)\s+([IVXLC]+|\d+)\b\s*[—–:.-]?\s*(.*)$", re.S
)
# The volume's running head over an Act's first page, "6. The Water Act, Cap. 152.", "4. The National Forestry and
# Tree Planting Act, 8/2003.": a notice, not section 6.
UG_VOLUME_HEAD = re.compile(
    r"^\d{1,3}\.\s+The\s+[^.]{3,120}?\bAct\b[^.]*,\s*(?:Cap\.\s*\d+[A-Z]?|\d{1,3}/\d{4})\.?$", re.I
)
# "… is amended by inserting immediately after subsection (3), the following new subsections— “(4) For …": the
# words that introduce a quotation, then its opening mark on the same line.
UG_AMENDS_INLINE = re.compile(
    r"\b(?:substitut|insert|replac|add|alter)\w*\b.{0,240}?\bthe\s+following\b[^“\"]{0,60}?[:—–-]\s*[“\"]",
    re.I | re.S,
)
# "SCHEDULE—continued", "SCHEDULE -continued" at the head of a schedule's next page.
UG_SCHEDULE_CONTINUED = re.compile(
    r"^(?:(?:" + "|".join(ORDINALS) + r")\s+)?schedule(?:\s+(?:[ivxlc]+|\d+))?\s*[-—–]+\s*continued\b", re.I
)
# "Section 1", "ss. 2, 295", "Sections 4, 7(2)": the sections a schedule serves, on a line of their own.
UG_SCHEDULE_REFERENCE = re.compile(
    r"^(?:ss?\.|sections?)\s*\d+[A-Z]?(?:\(\w+\))*(?:\s*(?:,|and)\s*\d+[A-Z]?(?:\(\w+\))*)*\.?$", re.I
)
# A term between double marks may hold an apostrophe: "“voters' register” means …", "“voters' roll” means …".
UG_DEFINITION = re.compile(
    r"^(?:‘‘|''|[“\"‘'])((?<=[“\"])[^”\"]{1,120}|[^”\"’']{1,120})(?:’’|''|[”\"’'])" + DEFINES
)
UG = Drafting(
    title=UG_TITLE,
    part=UG_PART,
    definition=UG_DEFINITION,
    title_chapter_follows=UG_TITLE,
    notices=(MEMORANDUM, UG_ASSENT, UG_LIBRARY, UG_VOLUME_HEAD),
    certificate=UG_CERTIFICATE,
    numbered_headings=True,
    quotations=True,
    running_heads=True,
    margin_words=True,
    long_entry_ends_contents=False,
    subsection_ends_contents=True,
    schedule_line=UG_SCHEDULE_LINE,
    schedule_continued=UG_SCHEDULE_CONTINUED,
    schedule_reference=UG_SCHEDULE_REFERENCE,
    late_headings=True,
    endnotes=UG_ENDNOTES,
    amends_inline=UG_AMENDS_INLINE,
    schedules_after_close=True,
    lone_section=True,
    romans_by_neighbours=True,
    provisions_required=True,
    languages=("en",),
)

# Nigeria's subsidiary instruments and the regulators' guidance (ng-subsidiary-1, ng-guidance-1) number their
# sections as the Acts do.
INSTRUMENT_SECTION = SECTION
# A decimal number, "19.1.", "6.2", "4.2.1.—General": the provision it opens is within the one its number
# extends.
DECIMAL = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){1,5})\.?(?=\s|$|[—–])")
# ng-guidance-2's: those, and a number printed against its heading, "5.1.Power Projects", "5.Eligibility Criteria".
# The number keeps its period and the word its capital, so a figure ("2.5.m") or a lettered one ("1.2.A") is none.
DECIMAL_UNSPACED = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){1,5})(?:\.?(?=\s|$|[—–])|\.(?=[A-Z][a-z]))")
SECTION_UNSPACED = re.compile(SECTION.pattern.replace(r"[—–-])\s*", r"[—–-]|[A-Z][a-z])\s*", 1))
# A decimal provision's first item, printed after its number in the same unit: "4.2.1.6.—(a) …".
DECIMAL_ITEM = re.compile(r"\s*[—–-]?\s*(\((?:[a-z]{1,2}|\d{1,3})\))(?=\s)")
# A margin note the reading kept in a provision's words, before its number ("Interpretation 1. In these …", "Records.
# 4.2.1.6.—(a) …"): a few words with no figure in them, never ending with the word the number belongs
# to ("Amendment of section 6. 5. …", "Note 2.— …").
MARGIN_WORDS = re.compile(r"^([A-Z][^\d;:“”\"()\[\]]{0,100}?)\s+(?=\d)")
AHEAD = 5  # how far ahead of the last a number read after margin words may be
LATE = 6  # how many lines after its section opened a heading printing its number may come (late_headings)
NUMBERED_WORDS = set(
    "section sections regulation regulations rule rules paragraph paragraphs article articles chapter part"
    " schedule form order item appendix annex no note notes table figure fig page area cap step".split()
)


def margin_note(text: str) -> re.Match | None:
    found = MARGIN_WORDS.match(text)
    words = found.group(1).split() if found else []
    if not words or len(words) > 12 or words[-1].strip(".,").casefold() in NUMBERED_WORDS:
        return None
    return found


# "PART I — PRELIMINARY", "Part II" (its title on the next line), "PART VII-MISCELLANEOUS", a
# rules of court's "ORDER 5 — COSTS"; never a sentence that begins with one ("Part 2 applies to …").
INSTRUMENT_PART = re.compile(
    r"^(?:PART|Part|ORDER|Order)\s+([IVXLC]+|\d+)\b(?!\s+[a-z(])\s*[—–:.-]?\s*(.*)$", re.S
)
PART_TOKENS = {"PART": "part", "ORDER": "order"}  # the word a part is printed with, and its locator token
# The instrument's title, in capitals: "… (LABELLING) REGULATIONS, 2024", "… COURT
# RULES, 2024", "GUIDELINES ON …"; never a part, an Order or the contents' heading.
INSTRUMENT_TITLE = re.compile(
    r"^(?!(?:PART|CHAPTER|ORDER|ARRANGEMENT|SCHEDULE|TABLE)\b)(?:"
    r"[A-Z0-9][A-Z0-9 ,.'’()&/-]*\s(?:REGULATIONS?|RULES|ORDER|DIRECTIONS?|GUIDELINES?)(?:,?\s*\d{4})?\.?"
    r"|(?:REGULATIONS?|RULES|GUIDELINES?|DIRECTIONS?)\s(?:ON|FOR|OF)\s[A-Z0-9 ,.'’()&/-]+)$"
)
INSTRUMENT_CONTENTS = re.compile(
    r"^(?:arrangement\s+of\s+(?:sections|clauses|articles|paragraphs|regulations|rules|orders)\b"
    r"|(?:arrangement|(?:table\s+of\s+)?contents)\s*[.:]?$)",
    re.I,
)
# What a statutory instrument prints before its first provision: its commencement, the powers it is made
# under, an order's recitals ("Commencement. [1st March, 2013] In exercise of the powers …", "WHEREAS:").
INSTRUMENT_PREAMBLE = re.compile(
    r"^(?:commencement(?:\s+date)?\s*[.:]?\s*(?:\[|\(|\d|in\s+(?:the\s+)?exercise\b)"
    r"|in\s+(?:the\s+)?exercise\s+of\b|whereas\b|now\s+therefore\b)",
    re.I,
)
# The closing words, after the last provision or schedule: "MADE at Abuja this …", "MADE by the Minister at
# Enugu …", "Dated this 1st day of …", "GIVEN under my hand …", and the explanatory note; never a
# form's blank ("DATED this ........ day of …").
INSTRUMENT_CLOSING = re.compile(
    r"^(?:(?:made|issued|given|dated|signed|done)\b(?:\s+by\b[^.]{0,80}?)?"
    r"\s+(?:at|this|the|on|in|under\s+(?:my|our)\s+hand)\b(?!.*\.{4})|explanatory\s+note\b)",
    re.I | re.S,
)
INSTRUMENT_REFERENCE = re.compile(  # "(Regulation 8)", "(Order 3, rule 20)" under a schedule's name
    r"^\((?:regulations?|regs?\.?|rules?|r\.|paragraphs?|paras?\.?|sections?|ss?\.|orders?)\s.{0,160}\)\.?$",
    re.I | re.S,
)
INSTRUMENT_SCHEDULE = re.compile(
    r"^(?:(" + "|".join(ORDINALS) + r")\s+(?:schedule|appendix|annex)|(?:schedule|appendix|annexure|annex)"
    r"(?:\s*[:.—–-]?\s*([ivxlc]+|\d+|(?-i:[A-Z]))(?!\w))?)(?!\w)(?!\s+to\s+the\b)",
    re.I,
)
NG_INSTRUMENT = Drafting(
    preamble=INSTRUMENT_PREAMBLE,
    contents=INSTRUMENT_CONTENTS,
    part=INSTRUMENT_PART,
    definition=DEFINITIONS,
    # The Official Gazette's cover ("UNITY AND FAITH, PEACE AND PROGRESS", the issue, its Government Notice).
    notices=(re.compile(r"^(?:extraordinary\s+)?unity\s+and\s+faith\b", re.I), MEMORANDUM),
    certificate=INSTRUMENT_CLOSING,
    title=INSTRUMENT_TITLE,
    reference=INSTRUMENT_REFERENCE,
    section=INSTRUMENT_SECTION,
    schedule=INSTRUMENT_SCHEDULE,
    numbered_headings=True,
    decimal=True,
    restarting=re.compile(r"^(?:ORDER|Order)\s"),
    contents_end_on_repeat=True,
    schedules_after_close=True,
    reference_any_unit=True,
    running_heads=True,
    front_until_contents=True,
    margin_words=True,
    schedule_titles_inline=True,
)
NG_GUIDANCE_2_DRAFTING = replace(NG_INSTRUMENT, section=SECTION_UNSPACED, decimal_unspaced=True)
# Uganda's statutory instruments (ug-instrument-1). The title is printed above the arrangement and again over the
# preamble, in capitals or not: "THE … REGULATIONS, 2003." then "The … Regulations, 2003."
UG_INSTRUMENT_TITLE = re.compile(
    r"^the\s+.{3,240}?\b(?:regulations?|rules|order)(?:,?\s*\(?\d{4}\)?)?\.?$", re.I | re.S
)
# The powers it is made under, before "IN EXERCISE of …": "(Under section 151 of the Insurance Act, 2017, …)",
# "(Made under sections 96(1) and 96A of …)".
UG_INSTRUMENT_PREAMBLE = re.compile(
    INSTRUMENT_PREAMBLE.pattern
    + r"|^\((?:made\s+)?under\s+(?:the\s+)?(?:sections?|regulations?|ss?\.|paragraph|article|the\b)",
    re.I,
)
# "SCHEDULES." over the schedules, and a schedule's name that is never "SCHEDULES" (read as Schedule S).
UG_SCHEDULES = re.compile(r"^SCHEDULES\s*[.:]?\s*$", re.I)
UG_INSTRUMENT_SCHEDULE = re.compile(r"^(?!schedules\b)" + INSTRUMENT_SCHEDULE.pattern[1:], re.I)
# The signer's name and office, which close the text: "TWAHA KAAWAASE KIGONGO, Chairperson, Capital Markets
# Authority", "HON. MATIA KASAIJA, Minister of Finance, …", "E. TUMUSIIME-MUTEBILE, Governor, Bank of Uganda."
# Uganda's instruments print no "Made at …"; "Dated this …" and "Signed …" are a form's blanks.
UG_SIGNER = re.compile(
    r"^(?:HON\.?\s+|DR\.?\s+|PROF(?:ESSOR)?\.?\s+|ENG\.?\s+)?(?-i:[A-Z][A-Z.'’ -]{2,70}?),\s*(?:Hon\.\s*)?"
    r"(?:Minister|Chairperson|Chairman|(?:Deputy\s+)?Governor|(?:Chief\s+)?Executive\s+Director|Chief\s+Executive"
    r"|Director|Commissioner|Registrar|Chief\s+Justice|Secretary|Attorney|Speaker)\b",
    re.I,
)
# The same on two lines, as the gazette prints them: the name in capitals, then the office and nothing more.
UG_SIGNER_NAME = (
    r"(?:(?:HON|RT|DR|PROF(?:ESSOR)?|ENG|MAJ|GEN|COL|LT|MR|MRS|MS)\b\.?\s+|\((?:DR|PROF|ENG)\.?\)\s*){0,3}"
    r"(?:(?!(?:CHIEF|EXECUTIVE|OFFICER|DIRECTOR|MINISTER|CHAIRPERSON|CHAIRMAN|GOVERNOR|SECRETARY|REGISTRAR"
    r"|COMMISSIONER|BEFORE|THE|OF|AND|FOR|ACT|SCHEDULES?|REGULATIONS?|RULES?|FORM|PART)\b)[A-Z][A-Z.'’-]*\s+){1,5}"
    r"(?!(?:OFFICER|DIRECTOR|ACT|SCHEDULES?|REGULATIONS?|RULES?|FORM|PART)\b)[A-Z][A-Z'’-]+"
    r"(?:\s*\(M\.?P\.?\))?[,.]?"
)
UG_SIGNER_OFFICE = (
    r"(?:Hon\.\s*)?(?:(?:Deputy|Acting|Ag\.|Vice)[\s-]+)?(?:(?:State\s+)?Minister|Chairperson|Chairman|Governor"
    r"|(?:Chief\s+)?Executive\s+Director|Chief\s+Executive|Director|Commissioner(?!\s+for\s+Oaths)|Registrar"
    r"|Chief\s+Justice|Secretary|Attorney|Speaker)\b(?!\s+(?:shall|may|is|means|has|must)\b)[^.;:“”\"]{0,120}\.?"
)
UG_SIGNED = re.compile(
    rf"(?:^|(?<=[.;:”\"’)*_])\s*|(?<=[a-z0-9])\s+|\s+(?=HON\b|\(DR\b))"
    rf"(?P<name>{UG_SIGNER_NAME})\s+(?P<office>{UG_SIGNER_OFFICE})\s*$"
)
UG_SIGNED_LINES = (re.compile(rf"^{UG_SIGNER_NAME}$"), re.compile(rf"^{UG_SIGNER_OFFICE}$"))
# The Statutory Instruments Supplement's masthead: "STATUTORY INSTRUMENTS SUPPLEMENT No. 21 … to The Uganda
# Gazette No. 47, …".
UG_SUPPLEMENT = re.compile(r"^STATUTORY\s+INSTRUMENTS\s+SUPPLEMENT\b", re.I)
UG_INSTRUMENT_DRAFTING = replace(
    NG_INSTRUMENT,
    title=UG_INSTRUMENT_TITLE,
    definition=UG_DEFINITION,
    preamble=UG_INSTRUMENT_PREAMBLE,
    notices=(MEMORANDUM, UG_SUPPLEMENT, UG_LIBRARY),
    masthead=UG_SUPPLEMENT,
    certificate=UG_SIGNER,
    signed_lines=UG_SIGNED_LINES,
    endnotes=UG_ENDNOTES,
    schedule=UG_INSTRUMENT_SCHEDULE,
    schedules_heading=UG_SCHEDULES,
    quotations=True,
    amends_inline=UG_AMENDS_INLINE,
    long_entry_ends_contents=False,
    recent_repeat_continues=3,
    unheaded_contents=True,
    romans_by_neighbours=True,
    provisions_required=True,
    languages=("en",),
)
# Tanzania's regulations (tz-instrument-1) print as Uganda's do, but for the powers, "(Made under section 29)",
# which stand above the arrangement as well as over the body; the signer's office under the place and date
# ("Dodoma, 2nd June, 2022"), and "Minister for Finance" for "Minister of".
TZ_CLOSING = re.compile(
    r"^(?:dodoma|dar[\s-]+es[\s-]+salaam|zanzibar|arusha)\s*[,.:]?\s*(?:(?:\d|\.{2,}|…|_{2,})|this\b|date|$)",
    re.I,
)
TZ_INSTRUMENT_DRAFTING = replace(
    UG_INSTRUMENT_DRAFTING,
    margin_words_ahead=10,
    certificate=re.compile(rf"{UG_SIGNER.pattern}|{TZ_CLOSING.pattern}", re.I),
)
# Nigeria's colonial and regional legislation, 1908–1964, as the bound volumes print it (ng-colonial-1): the
# instruments' drafting, with the long title under the Governor's name and style ("… Governor, Eastern Region
# A LAW TO MAKE PROVISION …", "Title. A LAW TO …"), "AN ORDINANCE TO", "A PROCLAMATION", "Enacted by the
# Governor …", "BE IT ENACTED …" and a notice's "DATE OF COMMENCEMENT : …" opening the preamble.
LONG_TITLE = r"(?-i:A\s+LAW\s+TO|AN?\s+ORDINANCE\s+(?:TO|FOR)|AN\s+ACT\s+TO|A\s+PROCLAMATION)\b"
COLONIAL_PREAMBLE = re.compile(
    rf"^(?:(?:.{{0,300}}?\s)?{LONG_TITLE}|(?:\[[^\]]{{0,40}}\]\s*)?(?:be\s+it\s+(?:therefore\s+)?enacted\b"
    r"|enacted\s+by\s+the\b|date\s+of\s+commencement\b)"
    r"|commencement(?:\s+date)?\s*[.:]?\s*(?:\[|\(|\d|in\s+(?:the\s+)?exercise\b)|in\s+(?:the\s+)?exercise\s+of\b"
    r"|whereas\b|now\s+therefore\b)",
    re.I | re.S,
)
# The instrument's title in capitals, as the instruments' own, and a Law's, Ordinance's, Proclamation's,
# bye-laws', notice's or instrument's ("THE … (CONSERVANCY) BYE-LAWS, 1956"); never its long title ("A LAW TO
# AMEND THE … LAW, 1954.").
COLONIAL_TITLE = re.compile(
    rf"^(?!(?:PART|CHAPTER|ORDER|ARRANGEMENT|SCHEDULE|TABLE)\b|{LONG_TITLE})[A-Z0-9][A-Z0-9 ,.'’()&/-]*\s"
    r"(?:REGULATIONS?|RULES|ORDER|BYE-?\s?LAWS|LAW|ORDINANCE|PROCLAMATION|NOTICE)(?:,?\s*\d{4})?\.?$"
)
# The closing words as the instruments', and the Clerk's certificate after a Law ("This printed impression has
# been carefully compared by me with the Bill …").
COLONIAL_CLOSING = re.compile(
    rf"{INSTRUMENT_CLOSING.pattern}|^this\s+printed\s+impression\s+has\s+been\s+carefully\s+compared\b",
    re.I | re.S,
)
# A part as the instruments', after any separators: "PART I.—INTRODUCTORY" is titled "INTRODUCTORY".
COLONIAL_PART = re.compile(
    r"^(?:PART|Part|ORDER|Order)\s+([IVXLC]+|\d+)\b(?!\s+[a-z(])\s*[—–:.-]*\s*(.*)$", re.S
)
NG_COLONIAL_DRAFTING = replace(
    NG_INSTRUMENT,
    quotations=True,
    preamble=COLONIAL_PREAMBLE,
    title=COLONIAL_TITLE,
    certificate=COLONIAL_CLOSING,
    part=COLONIAL_PART,
)
# Ghana's instruments, decrees and regulators' guidance (gh-instrument-1, gh-decree-1, gh-guidance-1). A
# provision's number as Ghana prints it ("3. (1) A data provider …", "4.—(1) …"), and the newer print's
# heading "Regulation 1—Purpose of Regulations", whose words after the dash are the heading; never a sentence
# ("Section 5 of the Act applies").
GH_INSTRUMENT_SECTION = re.compile(
    r"^(?:(?:Regulation|Rule|Paragraph|Section|Article)\s+(?=\d{1,3}[A-Z]{0,2}\s*[—–]))?"
    r"(\d{1,3}[A-Z]{0,2})(?:\.(?=\s|$|[—–-])|\s*(?=[—–]))\s*(?:[—–-]\s*)?(?:(\((\d{1,3}[A-Z]?)\))(?=\s|$))?"
)
# "PART I—PRELIMINARY", "PART 2", a revised decree's "PART ONE" (its heading on the next line), and a rules of
# court's "ORDER 5"; never a sentence that begins with one.
GH_PART_NUMBERS = "ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN|ELEVEN|TWELVE|THIRTEEN|FOURTEEN|FIFTEEN"
GH_PART = re.compile(
    rf"^(?:PART|Part|ORDER|Order)\s+([IVXLC]+|\d+|{GH_PART_NUMBERS})\b(?!\s+[a-z(])\s*[—–:.-]?\s*(.*)$", re.S
)
GH_INSTRUMENT_DRAFTING = replace(
    GH,
    preamble=INSTRUMENT_PREAMBLE,
    enacting=INSTRUMENT_PREAMBLE,  # its one paragraph "IN exercise of the powers …", then the first group heading
    contents=INSTRUMENT_CONTENTS,
    part=GH_PART,
    reference=INSTRUMENT_REFERENCE,
    reference_any_unit=True,
    schedule=INSTRUMENT_SCHEDULE,
    section=GH_INSTRUMENT_SECTION,
    numbered_headings=True,
    contents_end_on_repeat=True,
    running_heads=True,
    restarting=re.compile(r"^(?:ORDER|Order)\s"),
)
# Regulators' guidance numbers as instruments do, by decimals ("3.1.1."), or as a Bank of Ghana directive
# does: lettered headings, "1)" provisions that restart under each, "(a)" and "i." items.
GH_GUIDANCE_DRAFTING = replace(
    GH_INSTRUMENT_DRAFTING,
    decimal=True,
    long_decimal_ends_contents=True,
    lettered_parts=True,
    dotted_romans=True,
)
GUIDANCE_CONTENTS = re.compile(
    r"^(?:(?:arrangement|table|list)\s+of\s+(?:contents?|guidelines?|directives?|paragraphs|parts|sections|clauses"
    r"|articles|rules)\b|(?:arrangement|contents?)\s*[.:]?$)",
    re.I,
)
# Ghana's part, and "PART1-PRELIMINARY" with no space.
GUIDANCE_PART = re.compile(
    rf"^(?:PART|Part)(?:\s+|(?=\d))([IVXLC]+|\d+|{GH_PART_NUMBERS})\b(?!\s+[a-z(])\s*[—–:.-]?\s*(.*)$", re.S
)
# As Ghana's instruments number, and "17.(1) The record …" with no space.
GUIDANCE_SECTION = re.compile(
    r"^(?:(?:Regulation|Rule|Paragraph|Section|Article)\s+(?=\d{1,3}[A-Z]{0,2}\s*[—–]))?"
    r"(\d{1,3}[A-Z]{0,2})(?:\.(?=\s|$|[—–-]|\(\d{1,3}[A-Z]?\)(?:\s|$))|\s*(?=[—–]))\s*(?:[—–-]\s*)?"
    r"(?:(\((\d{1,3}[A-Z]?)\))(?=\s|$))?"
)
# The four countries' guidance (GuidanceBuilder): Ghana's, whose contents the builder ends itself, in English only.
GUIDANCE_DRAFTING = replace(
    GH_GUIDANCE_DRAFTING,
    section=GUIDANCE_SECTION,
    contents=GUIDANCE_CONTENTS,
    part=GUIDANCE_PART,
    restarting=None,
    schedule_titles_inline=True,
    languages=("en",),
)
# South Africa's notices, regulations, proclamations and rules (za-instrument-1): the department and the notice's
# number, the Minister's words ("I, Ada Zorbel, Minister of …, hereby, in terms of section 7 of the … Act …"), then
# the Schedule that holds the regulations.
ZA_NOTICE_PREAMBLE = re.compile(
    r"^(?:I,?\s+(?:[A-Z]|the\b)|(?:the|under|in\s+terms\s+of|by\s+virtue\s+of|it\s+is\s+hereby|notice\s+is\s+hereby|whereas"
    r"|now\s+therefore|acting\s+(?:under|in))\b).{20,}",
    re.I | re.S,
)
# "… is hereby amended by the substitution for regulation 4.2 of the following regulation:", "The following regulation
# is hereby substituted for regulation 9 of the Regulations:", "… by the addition of the following-".
ZA_AMENDS = re.compile(
    r"(?:(?:\b(?:substitution|insertion|replacement|amendment|addition(?!\s+to\b)),?\s+(?:of|in|for|after|at|before|from|to|and)\b"
    r"|\bby\s+(?:substitut|insert|replac|add|amend)ing\b"
    r"|\b(?:is|are|be)\s+(?:hereby\s+(?:[\w,]+\s+){0,8})?(?:substituted|inserted|replaced|added|amended)\b"
    r"|(?:^\W*(?:\w{1,4}(?:\.\w{1,3})*[.)]?\s+)?|,\s+)(?:substitute|insert|replace|add|amend)\b)"
    r".{0,400}?\b(?:the\s+following|as\s+follows)\b[^:]{0,120}?"
    r"|\bthe\s+following\b.{0,120}?\b(?:is|are)\s+(?:hereby\s+)?(?:substituted|inserted|added)\b[^:]{0,200}?)[:—–-]+\s*$",
    re.I | re.S,
)
# An amending notice's own clause, never the words it quotes: "(a) by the substitution for …", "(b) the insertion of …".
ZA_CLAUSE = re.compile(
    r"^\W{0,3}(?:\w{1,4}[.)]\s*)*(?:by\s+)?(?:the\s+)?(?:substitut|insert|delet|add|replac|renumber)\w*\b",
    re.I,
)
# The margin heading over the next amending clause, which ends a quotation whose closing mark was lost.
ZA_AMENDING_HEADING = re.compile(
    r"^(?:(?:further\s+)?(?:amendment|substitution|insertion|addition|repeal|deletion|withdrawal)s?\s+(?:of|in|to)\b"
    r"|short\s+title\b|commencement\b|title\s+and\s+commencement\b)",
    re.I,
)
ZA_SCHEDULE = re.compile(
    r"^(?:("
    + "|".join(ORDINALS)
    + r")\s+(?:schedule|appendix|annex)|(?:schedule|appendix|annexure|annex|bylae)"
    r"(?:(?:\s*[:.—–-]\s*|\s+|(?=[\"“'‘]))[\"“'‘]?([ivxlc]+|\d+(?-i:[A-Z])?|(?-i:[A-Z]\d{0,2}))(?![\w])[\"”'’]?)?)(?!\w)(?!\s+to\s+the\b)",
    re.I,
)
# "Index to Regulations", "CLASSIFICATION OF REGULATIONS", "Arrangement of Regulations".
ZA_INSTRUMENT_CONTENTS = re.compile(
    r"^(?:(?:arrangement|classification|index|table|list)\s+(?:of|to)\s+(?:the\s+)?(?:contents?|regulations|rules|sections|clauses"
    r"|parts|chapters)\s*[.:]?$|(?:arrangement|contents?|index)\s*[.:]?$)",
    re.I,
)
# A bargaining council's agreement: "CLAUSE 1 - SCOPE OF APPLICATION".
ZA_WORDED = re.compile(
    r"^(?:Clause|CLAUSE|Regulation|REGULATION|Rule|RULE)\s+(\d{1,3}[A-Z]{0,2})\s*[—–:-]\s*(\S.*)$", re.S
)
ZA_INSTRUMENT_DRAFTING = replace(
    GUIDANCE_DRAFTING,
    contents=ZA_INSTRUMENT_CONTENTS,
    worded=ZA_WORDED,
    bare_numbers=True,
    parts_in_chapters=True,
    preamble=ZA_NOTICE_PREAMBLE,
    enacting=None,
    schedule=ZA_SCHEDULE,
    quotations=True,
    amends=ZA_AMENDS,
    amends_inline=UG_AMENDS_INLINE,
)
# "The following sections are hereby inserted in the … Act, 1955, after section 12: “Reportable …", beside Uganda's order
# of the words ("… by inserting … the following— “").
ZA_ACT_AMENDS_INLINE = re.compile(
    UG_AMENDS_INLINE.pattern
    + r"|\bthe\s+following\b.{0,160}?\b(?:is|are)\s+(?:hereby\s+)?(?:substituted|inserted|added)\b[^:“\"]{0,200}?[:—–-]\s*[“\"]",
    re.I | re.S,
)
# "(a) by the deletion at the end of paragraph (a) …", and a section by which an amending Act speaks for itself.
ZA_LETTERED_CLAUSE = re.compile(
    r"^\W?\w{1,3}\)\s+by\s+the\s+(?:substitution|insertion|deletion|addition|omission)\b", re.I
)
ZA_AMENDING_SECTION = re.compile(
    r"^(\d{1,3})\.\s*(?:\(1\)\s*)?(?:(?:Sections?|Chapter|Part|Schedules?|Item|The\s+(?:long\s+title|Schedule))\b.{0,260}?"
    r"\b(?:is|are)\s+hereby\b|The\s+following\b.{0,160}?\b(?:is|are)\s+hereby\b|This\s+Act\s+(?:shall|is|may)\b"
    r"|The\s+laws\s+mentioned\b)",
    re.S,
)
ZA_PREAMBLE_HEADING = re.compile(r"^preamble\W*$", re.I)
# South Africa's Acts (za-act-1): their contents by every name the Gazette gives them, and the text an amending Act
# quotes (ZA_AMENDS).
ZA_ACT_DRAFTING = replace(
    ZA,
    contents=re.compile(
        r"^(?:[“\"]?(?:contents?\s+of\s+(?:the\s+)?act|arrangement\s+of\s+(?:the\s+)?(?:sections?|act|provisions)|table\s+of\s+(?:contents|sections))\b"
        r"|(?:contents?|index)(?:\s+(?:of|to)\s+(?:sections|act))?\s*[.:]?$)",
        re.I,
    ),
    quotations=True,
    amends=ZA_AMENDS,
    amends_inline=ZA_ACT_AMENDS_INLINE,
)
# South Africa's Constitution (za-constitution-1), in English: the Acts' drafting, with its own Preamble, the contents
# headed "CONTENTS", Schedules 1A, 6A and 6B, and Schedule 6's Annexures A to D.
ZA_CONSTITUTION_DRAFTING = replace(
    ZA,
    contents=re.compile(r"^(?:table\s+of\s+)?contents$", re.I),
    preamble=re.compile(r"^preamble$", re.I),
    schedule=ZA_SCHEDULE,
    provisions_required=True,
    languages=("en",),
)
# Uganda's Constitution (ug-constitution-1), as the Law Reform Commission prints it (ConstitutionBuilder).
UG_CONSTITUTION_CHAPTER = re.compile(
    r"^(?:CHAPTER|Chapter)\s+([A-Z][A-Za-z]{2,10})\b(?:\s*[—–]\s*|\s*$)(.*)$", re.S
)
UG_OBJECTIVES = re.compile(r"^national\s+objectives\s+and\s+directive\s+principles\b", re.I)
UG_OBJECTIVE = re.compile(r"^([IVX]{1,6})\.\s+(\S.*)$", re.S)
UG_CONSTITUTION_HISTORY = re.compile(r"^history\s*:\s", re.I)
UG_CONSTITUTION_DRAFTING = replace(
    UG,
    title=None,
    title_chapter_follows=None,
    notices=(),
    quotations=False,
    amends_inline=None,
    schedules_after_close=False,
    lone_section=False,
    endnotes=UG_CONSTITUTION_HISTORY,
    schedule_reference=re.compile(r"^Articles?\s+\d+.{0,60}$"),
)
DRAFTING = {
    UG_CONSTITUTION: UG_CONSTITUTION_DRAFTING,
    ZA_CONSTITUTION: ZA_CONSTITUTION_DRAFTING,
    **{rules: GUIDANCE_DRAFTING for rules in GUIDANCE},
    ZA_INSTRUMENT: ZA_INSTRUMENT_DRAFTING,
    NG_FEDERAL_ACT: replace(NG, listed_numbers=True),
    NG_FEDERAL_ACT_2: NG_2,
    NG_CONSTITUTION: NG_CONSTITUTION_DRAFTING,
    NG_DECREE: NG_DECREE_DRAFTING,
    EAC_ACT: EAC,
    KE_ACT: KE,
    ZA_ACT: ZA_ACT_DRAFTING,
    GH_ACT: GH,
    GH_ACT_2: GH_2,
    UG_ACT: UG,
    UG_INSTRUMENT: UG_INSTRUMENT_DRAFTING,
    TZ_INSTRUMENT: TZ_INSTRUMENT_DRAFTING,
    GH_INSTRUMENT: GH_INSTRUMENT_DRAFTING,
    GH_DECREE: GH_INSTRUMENT_DRAFTING,
    GH_GUIDANCE: GH_GUIDANCE_DRAFTING,
    NG_SUBSIDIARY: NG_INSTRUMENT,
    NG_GUIDANCE: NG_INSTRUMENT,
    NG_GUIDANCE_2: NG_GUIDANCE_2_DRAFTING,
    NG_COLONIAL: NG_COLONIAL_DRAFTING,
}


@dataclass
class Node:
    kind: str
    locator: str
    label: str = ""
    heading: str = ""
    parent: "Node | None" = None
    depth: float = -1  # provisions only: 0 section … 3 sub-paragraph
    children: list["Node"] = field(default_factory=list)
    leaves: list[int] = field(default_factory=list)  # indices of the leaves this node holds itself
    trim: dict[int, int] = field(default_factory=dict)  # leaf index -> bytes of the leaf before this node
    opens_at: int | None = None  # a byte offset where the node starts without holding the leaf there
    target: str | None = None  # contents entries: the locator the entry points to
    author: str = ""  # opinions: the judge who wrote it, when printed
    cell_states: dict[str, str] = field(default_factory=dict)  # tables: {"row,column": state}
    order: int = 0
    start: int = 0
    end: int = 0
    page_start: int | None = None
    page_end: int | None = None

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


@dataclass
class Structure:
    root: Node
    issues: list[Issue]
    rules_id: str | None  # None: no rules for the document's jurisdiction and type

    @property
    def nodes(self) -> list[Node]:
        return list(self.root.walk())

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.level == "error"]

    def canonical(self) -> list[dict]:
        """The nodes without identifiers, in document order: what an approval binds."""
        return [
            {
                "kind": n.kind,
                "locator": n.locator,
                "label": n.label,
                "heading": n.heading,
                "parent": n.parent.locator if n.parent else None,
                "order": n.order,
                "start_byte": n.start,
                "end_byte": n.end,
                "page_start": n.page_start,
                "page_end": n.page_end,
                **({"target": n.target} if n.kind == "contents_entry" else {}),
                **({"author": n.author} if n.kind == "opinion" else {}),
                **({"cell_states": n.cell_states} if n.cell_states else {}),
            }
            for n in self.nodes
        ]

    @property
    def structure_hash(self) -> str:
        return hashlib.sha256(canonical_json(self.canonical()).encode()).hexdigest()


def approval_covers(bound: tuple, made: tuple) -> bool:
    """Whether what an approval bound (its text's and structure's hashes, serialization profile and rules)
    is what is made of the document now. The rules may have moved on to ones that only add to those approved
    (ADDS_TO); the text and the structure must still be the same, byte for byte."""
    *was, approved_by = bound
    *now, rules_id = made
    return was == now and (approved_by == rules_id or approved_by in ADDS_TO.get(rules_id, ()))


def rules_key(document: dict) -> tuple[str, str]:
    """A document's jurisdiction (else its id's) and type (its details' document type, else its
    collection type)."""
    kind = document.get("document_type") or document.get("type") or document.get("kind") or ""
    return str(document.get("jurisdiction") or document.get("id", "")[:2]), str(kind).casefold()


def rules_for(document: dict) -> str | None:
    """The rules for a document's jurisdiction and type, or None where none are written."""
    return RULES.get(rules_key(document))


def for_document(document: dict, serialized: Serialized, pages: list[dict]) -> Structure:
    """A document's structure by the rules for its jurisdiction and type. Without rules, one node
    holds the whole text and an error says why, so the document can be neither approved nor
    published (TXP-01, DAT-05)."""
    rules_id = rules_for(document)
    if rules_id is not None:
        return derive(serialized, pages, rules_id, document.get("language"))
    jurisdiction, kind = rules_key(document)
    root = Node("document", "document", leaves=list(range(len(serialized.leaves))))
    finish(root, serialized.leaves)
    message = (
        f"No rules for this confirmed type: {kind.replace('_', ' ')} in {jurisdiction}. Correct the type in "
        "Details if it is wrong; if it is right, its pages wait for preparation."
        if document.get("type_confirmed")
        else f"No structure rules for {jurisdiction or '(no jurisdiction)'}/{kind or '(no type)'}: "
        "this layout is not supported yet"
    )
    issues = [Issue("error", NO_RULES, None, None, message)]
    mark_cells(root, serialized.leaves, issues)
    return Structure(root, issues, None)


def refused_language(rules_id: str, language: str | None) -> str | None:
    """Why an Act-style family's rules refuse a text's language (Drafting.languages), or None to read it. A text
    whose language is not set is read where the family names one language, and asked for where it names more."""
    drafting = DRAFTING.get(rules_id)
    if drafting is None or drafting.languages is None:
        return None
    if language is None:
        if len(drafting.languages) == 1:
            return None
        return f"{rules_id} is read in {', '.join(drafting.languages)}: set the document's language"
    if language in drafting.languages:
        return None
    return f"No structure rules for {rules_id} in {language}: this layout is not supported yet"


# "Article One: Purpose of these Guidelines", "ARTICLE 2": guidance printed in articles, as Rwanda's National Bank
# and the East African Community's directives are. Never a reference ("Article 5 of the Law provides …").
ARTICLE_LINE = re.compile(r"^(?:Article|ARTICLE)\s+(?:\d{1,3}|(?i:one))\s*(?::|$|(?-i:\s[A-Z]{3}))")


def prints_articles(leaves: list[Leaf]) -> bool:
    """Whether a regulator's guidance is in articles (rw-law-1's reading) rather than numbered sections."""
    return sum(1 for leaf in leaves if leaf.role == "text" and ARTICLE_LINE.match(leaf.text)) >= 2


def derive(
    serialized: Serialized, pages: list[dict], rules_id: str, language: str | None = None
) -> Structure:
    refused = refused_language(rules_id, language)
    if refused is not None:  # G12: held whole and never published, not misread
        root = Node("document", "document", leaves=list(range(len(serialized.leaves))))
        finish(root, serialized.leaves)
        issues = [Issue("error", NO_RULES, None, None, refused)]
        mark_cells(root, serialized.leaves, issues)
        return Structure(root, issues, rules_id)
    units = {(p["page"], i): unit for p in pages for i, unit in enumerate(p["units"])}
    if rules_id == RW_LAW:
        builder: Builder = RwandaBuilder(language or "en", serialized, units)
    elif rules_id == RW_TREATY:
        builder = TreatyBuilder(language or "en", serialized, units)
    elif rules_id == JUDGMENT:
        builder = JudgmentBuilder(serialized, units)
    elif rules_id in GUIDANCE and prints_articles(serialized.leaves):
        builder = RwandaBuilder("en", serialized, units)
    elif rules_id in GUIDANCE:
        builder = GuidanceBuilder(serialized, units, DRAFTING[rules_id])
    elif rules_id == UG_CONSTITUTION:
        builder = ConstitutionBuilder(serialized, units, DRAFTING[rules_id])
    elif rules_id == NG_CONSTITUTION:
        builder = NigerianConstitutionBuilder(serialized, units, DRAFTING[rules_id])
    elif rules_id == ZA_ACT:
        builder = ActOfParliamentBuilder(serialized, units, DRAFTING[rules_id])
    elif rules_id == ZA_INSTRUMENT:
        builder = NoticeBuilder(serialized, units, DRAFTING[rules_id])
    elif rules_id == TZ_INSTRUMENT:
        builder = TanzaniaBuilder(serialized, units, DRAFTING[rules_id])
    elif rules_id in DRAFTING:
        builder = ActBuilder(serialized, units, DRAFTING[rules_id])
    elif rules_id == OHADA_UNIFORM_ACT:
        builder = UniformActBuilder(language, serialized, units)
    elif rules_id in REGIONAL:
        builder = RegionalBuilder(ARTICLE_STYLES[rules_id], language, serialized, units)
    elif rules_id in ARTICLE_STYLES:
        builder = ArticleBuilder(ARTICLE_STYLES[rules_id], language, serialized, units)
    else:
        raise ValueError(f"No structure rules {rules_id!r}")
    builder.build()
    if rules_id in GUARDED:
        guard(builder)
    finish(builder.root, serialized.leaves)
    unlinked, joined = structure_inventory.link_items(serialized, builder.root)
    builder.issues = [
        i for i in builder.issues if i.code != "contents_unmatched" or (i.page, i.unit) not in joined
    ] + unlinked
    mark_cells(builder.root, serialized.leaves, builder.issues)
    return Structure(builder.root, builder.issues, rules_id)


# What blocks approval because the structure cannot be what the text prints (2026-12-10: ng-isa-2025 passed
# approval with 226 of its 376 contents entries resolving to nothing, its "1.—(1)" sections unread, under
# warnings nobody had to look at). Calibrated on the 455 texts public that day, and on the readings of 329
# Nigerian and 1,500 Rwandan documents in review: where many contents entries resolve to nothing, the numbers
# were lost ("6 (1)") or are not read, and approval waits. A provision numbered twice is the first warning
# instead: as often legitimate text (the statutes a ministerial order approves, a convention annexed to its
# ratification Act) as a fault (a missing first page, another instrument inside, a mistyped number).
UNMATCHED_AT_LEAST, UNMATCHED_SHARE = 3, 0.10
PROVISION_KINDS = ("section", "article")
# The rules it was calibrated on. Ghana's readings (1,275, unreviewed) would have 604 blocked: its Acts' "Section
# 1—Application" headings are not read yet, and its decrees and guidance number again in ways not yet studied.
GUARDED = (
    NG_FEDERAL_ACT,
    NG_FEDERAL_ACT_2,
    NG_CONSTITUTION,
    NG_DECREE,
    NG_COLONIAL,
    RW_LAW,
    UG_ACT,
    UG_INSTRUMENT,
    *GUIDANCE,
    TZ_INSTRUMENT,
)


def guard(builder: "Builder") -> None:
    """An error for a structure that misreads the text, many contents entries with no provision, and a warning
    for a section or article numbered twice outside a schedule or annex, ahead of the per-number ones."""
    unmatched = [issue for issue in builder.issues if issue.code == "contents_unmatched"]
    entries = sum(1 for node in builder.root.walk() if node.kind == "contents_entry")
    if len(unmatched) >= UNMATCHED_AT_LEAST and len(unmatched) >= UNMATCHED_SHARE * entries:
        first = unmatched[0]
        builder.issues.append(
            Issue(
                "error",
                "contents_mostly_unmatched",
                first.page,
                first.unit,
                f"{len(unmatched)} of the {entries} contents entries have no provision in the text: the structure "
                "rules are not reading how it numbers its provisions (as “1.—(1)” once was), or its "
                "numbers were lost (“3 (1)” for “3. (1)”). Find the first under “Contents "
                "entries with no provision”.",
            )
        )
    if builder.repeated_provisions:
        leaf, printed, published = builder.repeated_provisions[0]
        more = len(builder.repeated_provisions) - 1
        builder.issue(
            "warning",
            "repeated_provision",
            leaf,
            f"{printed} is numbered again{f', with {more} more' if more else ''} (published as {published}): a contents "
            "list or quoted text read as the body, another document's text inside this one, a mistyped number, or an "
            "annexed text with numbers of its own. Settle each before approving",
        )


def mark_cells(root: Node, leaves: list[Leaf], issues: list[Issue]) -> None:
    """The cells marked in each table onto the table's node, and what the marks mean for approval: an
    error, unless the table is inside a notice or the contents. A table whose rules give it no node
    of its own (rw-law-1) cannot carry its marks, so they are an error wherever it is."""
    holders = {index: node for node in root.walk() for index in node.leaves}
    for index, leaf in enumerate(leaves):
        if not leaf.cell_states:
            continue
        cells = sorted(leaf.cell_states.items(), key=lambda item: place(item[0]))
        (row, column), more = place(cells[0][0]), len(cells) - 1
        where = f"Row {row + 1}, column {column + 1} is marked {cells[0][1]}"
        if more:
            where += f" (and {more} more cell{'s' if more > 1 else ''})"
        node = holders.get(index)
        if node is not None and node.kind == "table":
            node.cell_states = dict(cells)
            above, operative = node.parent, True
            while above is not None and operative:
                operative, above = above.kind not in NOT_OPERATIVE, above.parent
            if not operative:
                message = f"{where}, in a table that is not operative text: the text can be approved with it"
                issues.append(Issue("warning", "cell_state", leaf.page, leaf.unit, message))
                continue
        message = f"{where}: an operative or schedule table must be complete before the text is approved"
        issues.append(Issue("error", "incomplete_table", leaf.page, leaf.unit, message))


# --- shared machinery --------------------------------------------------------------------------------


class Builder:
    def __init__(self, serialized: Serialized, units: dict):
        self.leaves, self.units = serialized.leaves, units
        self.root = Node("document", "document")
        self.issues: list[Issue] = []
        self.locators: dict[str, Node] = {}
        self.pending_notes: list[int] = []  # margin notes waiting for the words they stand beside
        self.repeated_provisions: list[tuple[Leaf, str, str]] = []  # (where, as printed, as published)

    def unit(self, leaf: Leaf) -> dict:
        return self.units[(leaf.page, leaf.unit)]

    def issue(self, level: str, code: str, leaf: Leaf, message: str) -> None:
        self.issues.append(Issue(level, code, leaf.page, leaf.unit, message))

    def add(self, parent: Node, kind: str, locator: str, leaf: Leaf, **values) -> Node:
        """A new child node with a unique locator; a repeated one is suffixed and reported."""
        unique, count = locator, 1
        while unique in self.locators:
            count += 1
            unique = f"{locator}_{count}"
        if count > 1 and kind in PROVISION_KINDS:
            self.repeated_provisions.append((leaf, locator, unique))
        if count > 1:
            why = "is defined more than once" if kind == "definition" else "occurs more than once"
            hint = "" if kind == "definition" else "; a misread number?"
            self.issue("warning", "repeated_locator", leaf, f"{locator} {why} (published as {unique}){hint}")
        node = Node(kind, unique, parent=parent, order=len(parent.children), **values)
        parent.children.append(node)
        self.locators[unique] = node
        return node

    def hold(self, node: Node, index: int) -> None:
        node.leaves.append(index)

    def notes_to(self, node: Node, heading: bool) -> None:
        """Margin notes go to the node that holds their words; a section's first note is its heading."""
        for n, index in enumerate(self.pending_notes):
            self.hold(node, index)
            if heading and n == 0 and not node.heading:
                node.heading = self.leaves[index].text
        self.pending_notes = []

    def build(self) -> None:
        for index, leaf in enumerate(self.leaves):
            if leaf.role == "note":
                self.pending_notes.append(index)
            else:
                self.place(index, leaf)
        if self.pending_notes:  # notes whose unit had no words were refused by the serializer
            self.notes_to(self.root, heading=False)
        self.check_running_heads()

    def repeatable(self) -> set[int]:
        """Leaves that are neither running heads nor the first occurrence a later heading repeats: a
        contents list repeats the headings it lists (a Part's own heading is not a running head)."""
        return {
            i for node in self.root.walk() if node.kind in ("contents", "contents_entry") for i in node.leaves
        }

    def check_running_heads(self) -> None:
        listed = self.repeatable()
        headings = [
            leaf
            for index, leaf in enumerate(self.leaves)
            if leaf.role == "text" and self.unit(leaf).get("kind") == "heading" and index not in listed
        ]
        pages: dict[str, set[int]] = {}
        for leaf in headings:
            pages.setdefault(leaf.text.casefold(), set()).add(leaf.page)
        # A cover page's title, printed again once as the heading the next page opens with, is the
        # document's own title, not a running head (an NCC determination, pilot 2026-12-09). A cover holds
        # headings and short lines, no sentence; a title that comes back on a third page is still flagged.
        cover = min((leaf.page for leaf in self.leaves), default=0)
        on_cover = [leaf for leaf in self.leaves if leaf.page == cover]
        is_cover = bool(on_cover) and all(
            leaf.role == "text"
            and (
                self.unit(leaf).get("kind") == "heading"
                or (len(leaf.text.split()) <= 8 and not leaf.text.rstrip().endswith((".", ":", ";")))
            )
            for leaf in on_cover
        )
        seen: dict[str, Leaf] = {}
        for leaf in headings:
            first = seen.setdefault(leaf.text.casefold(), leaf)
            if is_cover and first.page == cover and pages[leaf.text.casefold()] == {cover, cover + 1}:
                continue
            if first is not leaf and first.page != leaf.page:
                self.issue(
                    "warning",
                    "running_head",
                    leaf,
                    f"“{leaf.text[:80]}” repeats the heading on page {first.page}: a running head to remove?",
                )


def finish(root: Node, leaves: list[Leaf]) -> None:
    """Spans and pages from the leaves each node holds and its descendants."""

    def visit(node: Node) -> None:
        starts = [leaves[i].start + node.trim.get(i, 0) for i in node.leaves]
        ends = [leaves[i].end for i in node.leaves]
        pages = [p for i in node.leaves for p in (leaves[i].page, leaves[i].last_page)]
        if node.opens_at is not None:
            starts.append(node.opens_at)
        for child in node.children:
            visit(child)
            starts.append(child.start)
            ends.append(child.end)
            pages += [p for p in (child.page_start, child.page_end) if p is not None]
        node.start, node.end = (min(starts), max(ends)) if ends else (0, 0)
        node.page_start, node.page_end = (min(pages), max(pages)) if pages else (None, None)

    visit(root)


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")[:60] or "x"


def number_of(label: str) -> str:
    return label.strip(".()").strip()


# --- ng-federal-act-1 and the other Commonwealth families ---------------------------------------------


SINGLE_ROMANS = ("i", "v", "x")  # the letters that are also roman numerals
INTRODUCES_ITEMS = re.compile(r"[—–:-]\s*$")  # "(h) fail to disclose …, including—"
ROMAN_NUMERALS = ("i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx").split()


def item_number(text: str) -> str | None:
    """The number a unit opens with, for telling its items apart: "(i)" gives "i", a section or subsection "",
    which ends the lists before it, and other words None."""
    found = LETTER.match(text) or ROMAN.match(text)
    if found and found.group(1):
        return found.group(1)
    return "" if SECTION.match(text) or SUBSECTION.match(text) else None


def roman_items(texts: list[str]) -> set[int]:
    """Of a document's units in order (an empty string for a note or a table), which units opening with "(i)", "(v)" or "(x)" print a roman numeral, the others being letters. One that
    cannot continue the letters before it is roman. Where it can ("(i)" after "(h)", "(v)" after "(u)" and
    "(iv)"), the next item decides, "(ii)" or "(j)"; where that does not either, the line before: one ending in a
    dash or a colon introduces a list within its own item."""
    numbers = [item_number(text) for text in texts]
    romans: set[int] = set()
    letter = roman = ""  # the last item read at each level
    for index, number in enumerate(numbers):
        if number is None:
            continue
        if not number:
            letter = roman = ""
            continue
        continues_letter = bool(letter) and letter_after(letter) == number
        if number not in SINGLE_ROMANS:
            if number in ROMAN_NUMERALS and not continues_letter:
                roman = number
            else:
                letter, roman = number, ""
            continue
        place = ROMAN_NUMERALS.index(number)
        continues_roman = place == 0 or roman == ROMAN_NUMERALS[place - 1]
        if continues_letter and continues_roman:
            following = next((n for n in numbers[index + 1 :] if n is not None), "")
            if following == number:  # "(i) … as follows—", "(i)"; or "(v)", the list's last, then the letter
                is_roman = not INTRODUCES_ITEMS.search(texts[index])
            elif following in (ROMAN_NUMERALS[place + 1], letter_after(number)):
                is_roman = following == ROMAN_NUMERALS[place + 1]
            else:
                before = next((text for text in reversed(texts[:index]) if text), "")
                is_roman = bool(INTRODUCES_ITEMS.search(before))
        else:
            is_roman = not continues_letter
        if is_roman:
            romans.add(index)
            roman = number
        else:
            letter, roman = number, ""
    return romans


def letter_after(letter: str) -> str:
    """The letter printed after this one in a list: "i" after "h", "ab" after "aa"."""
    return letter[:-1] + chr(ord(letter[-1]) + 1)


def missing_sections(root: Node) -> list[tuple[Node, str]]:
    """Where the sections, numbered through the text (Drafting.unbroken), skip a number: the section after the gap,
    and what to say. Asked again after a structure correction, which may have opened the missing one."""
    gaps, before = [], 0
    for node in root.walk():
        number = re.match(r"\d+", node.label or "") if node.kind == "section" else None
        if number is None:
            continue
        here = int(number.group(0))
        if here > before + 1:
            lost = (
                f"Section {before + 1} is"
                if here == before + 2
                else f"Sections {before + 1} to {here - 1} are"
            )
            message = (
                f"{lost} not found before section {here}: the words may be in a table, joined to another section on "
                "the page, or lost from the reading"
            )
            gaps.append((node, message))
        before = max(before, here)
    return gaps


class ActBuilder(Builder):
    def __init__(self, serialized: Serialized, units: dict, drafting: Drafting = NG):
        super().__init__(serialized, units)
        self.drafting = drafting
        self.region = "front"  # front, contents, preamble, body, schedules, endmatter
        self.container: Node = self.root  # where provisions and cross-headings go
        self.chapter: Node | None = None
        self.schedule: Node | None = None
        self.region_node: Node | None = None  # the open contents, preamble or notice
        self.stack: list[Node] = []  # open provisions, shallowest first
        self.awaiting_heading: Node | None = None  # a part or schedule whose heading may follow
        # Sections a number printed with a hyphen or a colon opened (listed_section), each with its line.
        self.listed_opened: list[tuple[str, Leaf]] = []
        self.last_section: tuple[int, str] | None = None
        self.counts: dict[str, int] = {}
        self.introduced: Node | None = None  # the provision whose words end by introducing a quotation
        self.introduced_by_dash = (
            False  # those words end with a colon or dash: the quotation needs no opening mark
        )
        self.quotation: Node | None = None  # the text it quotes, while it is open
        self.quotation_marked = False  # it opened with a quotation mark
        self.quotation_single = False  # it opened with a single mark (Drafting.single_marks)
        self.quoted_last: int | None = (
            None  # the last number the quoted text printed ("3." of a quoted schedule)
        )
        self.quotation_marks = 0  # the double quotation marks it has printed so far, opening one included
        self.inline_marks = (
            0  # the marks the introducing line printed after its words (Drafting.amends_inline)
        )
        self.enacted = False  # the preamble holds the enacting words (Drafting.enacting)
        self.listed_chapter: str | None = None  # the chapter the contents list parts under
        self.listed_part: str | None = None  # the Order the contents list rules under (Drafting.restarting)
        self.restart: Node | None = None  # the open Order whose rules restart their numbering
        self.lettered_restarts: bool | None = None  # see lettered_restart
        self.decimals: set[int] = set()  # the decimal provisions (Drafting.decimal), by id
        self.last_decimal: tuple[int, ...] | None = None
        self.titles: set[int] = set()  # leaves that print the Act's title (Drafting.title)
        self.contents_start = self.first_contents() if drafting.front_until_contents else -1
        self.unheaded = self.unheaded_contents() if drafting.unheaded_contents else -1
        self._numbers_sections: bool | None = None  # see lone_section
        self.romans: set[int] | None = None  # see letter_or_roman

    def first_contents(self) -> int:
        """The leaf the contents open with, where it comes before any provision; else -1."""
        for index, leaf in enumerate(self.leaves):
            text = leaf.text
            if leaf.role != "text":
                continue
            if self.drafting.contents.match(text):
                return index
            if self.drafting.section.match(text) or self.decimal(text):
                return -1
        return -1

    def unheaded_contents(self) -> int:
        """The leaf contents with no heading open with (Drafting.unheaded_contents): the first after the title,
        where the title is printed again after at least three short numbered lines and nothing between the two
        is a contents heading, enabling words or a numbered line as long as a provision's words; else -1."""
        drafting, first, numbered = self.drafting, None, 0
        for index, leaf in enumerate(self.leaves):
            text = leaf.text
            if leaf.role != "text":
                continue
            if drafting.contents.match(text) or drafting.preamble.match(text):
                return -1
            if drafting.title and drafting.title.match(text):
                if first is None:
                    first = index
                    continue
                return first + 1 if numbered >= 3 else -1
            if drafting.section.match(text):
                if first is None or len(text) > 150:
                    return -1
                numbered += 1
        return -1

    def next_number(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def repeatable(self) -> set[int]:
        listed = super().repeatable() | self.titles  # the title, on the cover and again before the long title
        if self.drafting.parts_in_chapters:  # each chapter has its own "Part A"
            listed |= {node.leaves[0] for node in self.root.walk() if node.kind == "part" and node.leaves}
        return listed

    def signed_here(self, index: int) -> bool:
        """Whether this line is the signer's name and the next the office (Drafting.signed_lines)."""
        if not self.drafting.signed_lines or index + 1 >= len(self.leaves):
            return False
        lines = self.leaves[index : index + 2]
        if lines[0].page != lines[1].page or any(line.role != "text" for line in lines):
            return False
        name, office = self.drafting.signed_lines
        return bool(name.match(lines[0].text) and office.match(lines[1].text))

    def masthead_goes_on(self, leaf: Leaf) -> bool:
        """Whether this line repeats the masthead of the notice open on the same page (Drafting.masthead)."""
        masthead, notice = self.drafting.masthead, self.region_node
        return bool(
            masthead
            and masthead.match(leaf.text)
            and notice is not None
            and notice.kind == "notice"
            and masthead.match(notice.heading or "")
            and self.leaves[notice.leaves[0]].page == leaf.page
        )

    def place(self, index: int, leaf: Leaf) -> None:
        unit, text, drafting = self.unit(leaf), leaf.text, self.drafting
        heading_unit = unit.get("kind") == "heading"
        awaiting, self.awaiting_heading = self.awaiting_heading, None
        if leaf.role in ("caption", "table"):
            self.table(index, leaf)
            return
        certificate = drafting.certificate.match(text) if drafting.certificate else None
        certificate = certificate or self.signed_here(index)
        endnote = drafting.endnotes.match(text) if drafting.endnotes else None
        if (certificate or endnote) and self.region in ("body", "schedules", "endmatter"):
            self.notes_to(
                self.open_region("endmatter", "notice", f"notice_{self.next_number('notice')}", leaf), False
            )
            self.hold(self.region_node, index)
            return
        if self.region == "endmatter":
            line = drafting.schedule_line
            if drafting.schedules_after_close and (
                self.schedule_named(text, unit) or (line is not None and line.match(text))
            ):
                self.body(index, leaf, unit, heading_unit, awaiting)  # the instrument's own, after its date
                return
            self.notes_to(self.region_node, False)
            self.hold(self.region_node, index)
            return
        if drafting.title and self.region in ("front", "contents") and drafting.title.match(text):
            self.root.heading = self.root.heading or text  # the document's title, which ends the contents
            self.titles.add(index)
            self.region, self.region_node = "front", None
            self.notes_to(self.root, False)
            self.hold(self.root, index)
            return
        if self.region == "front":
            opens = (
                *drafting.notices,
                drafting.contents,
                drafting.preamble,
                drafting.section,
                drafting.part,
                CHAPTER,
            )
            first = not self.root.leaves and not self.root.children and not drafting.title
            if first and heading_unit and not any(pattern.match(text) for pattern in opens):
                self.root.heading = text  # the document's title
                self.notes_to(self.root, False)
                self.hold(self.root, index)
                return
            if any(pattern.match(text) for pattern in drafting.notices) and not self.masthead_goes_on(leaf):
                node = self.open_region("front", "notice", f"notice_{self.next_number('notice')}", leaf)
                node.heading = text
                self.notes_to(node, False)
                self.hold(node, index)
                return
        if self.region in ("front", "contents", "preamble") and self.lfn_chapter(index, text):
            if self.region == "contents":  # the title printed again after the contents: they end here
                self.region, self.region_node = "front", None
            self.titles.add(index)
            self.notes_to(self.region_node or self.root, False)
            self.hold(self.region_node or self.root, index)
            return
        if self.region in ("front", "contents") and drafting.preamble.match(text):
            node = self.open_region("preamble", "preamble", "preamble", leaf)
            self.notes_to(node, False)
            self.hold(node, index)
            if drafting.enacting and drafting.enacting.match(text):  # "IN exercise of the powers …" alone
                self.enacted = True
            return
        opening = ("front", "preamble") if drafting.contents_after_preamble else ("front",)
        if self.region in opening and drafting.contents.match(text):
            node = self.open_region("contents", "contents", "contents", leaf)
            node.heading = text
            self.notes_to(node, False)
            self.hold(node, index)
            return
        if self.region == "front" and index == self.unheaded:  # the contents, their heading lost
            self.open_region("contents", "contents", "contents", leaf)
        if self.region == "contents" and not self.contents_ends(leaf, unit):
            self.contents_entry(index, leaf, unit)
            return
        if self.region == "front" and index < self.contents_start:  # a part's heading above the contents
            if self.drafting.part.match(text):
                self.titles.add(index)  # printed again over the body, as the title is
            self.notes_to(self.region_node or self.root, False)
            self.hold(self.region_node or self.root, index)
            return
        if self.region == "preamble" and heading_unit and self.lone_section():
            # The one section of a text that numbers none, headed by this line (Drafting.lone_section).
            self.region, self.region_node = "body", None
            node = self.add(self.container, "section", "sec_1", leaf, depth=SECTION_DEPTH)
            node.heading = text
            self.stack.append(node)
            self.notes_to(node, heading=True)
            self.hold(node, index)
            return
        if (
            self.region in ("front", "contents", "preamble")
            and not self.body_starts(text, heading_unit)
            and not self.listed_first(leaf)
        ):
            self.notes_to(self.region_node or self.root, False)
            self.hold(self.region_node or self.root, index)
            if self.region == "preamble" and drafting.enacting and drafting.enacting.match(text):
                self.enacted = True
            return
        if self.region in ("front", "contents", "preamble"):
            # A family whose contents end where the text prints again what they list has no enacting words
            # to wait for (a guideline, an order).
            if self.region == "contents" and not (
                drafting.contents_after_preamble or drafting.contents_end_on_repeat
            ):
                self.issue(
                    "warning", "contents_unclosed", leaf, "The contents end without the enacting words"
                )
            self.region, self.region_node = "body", None
        if self.region == "body" and self.quoting(index, leaf):
            return
        self.body(index, leaf, unit, heading_unit, awaiting)
        quoting = self.region == "body" and self.drafting.quotations and bool(self.stack)
        if quoting and self.drafting.quoted_strictly and self.left_open(text):
            # The opening mark on the introducing line itself comes first: gh-act-2's introducing words take any
            # ending, this line's included.
            self.introduced, self.introduced_by_dash = self.stack[-1], True
            self.inline_marks = self.left_open(text)
        elif (
            self.region == "body"
            and self.drafting.quotations
            and self.stack
            and self.drafting.amends.search(text)
        ):
            self.introduced = self.stack[-1]
            self.introduced_by_dash = bool(re.search(r"[:—–-]\s*$", text))
            self.inline_marks = 0
        elif (
            self.region == "body" and self.drafting.quotations and self.stack and self.drafting.amends_inline
        ):
            marks = self.left_open(text)
            if marks:  # "… the following— “(4) Where a person …" with no closing mark: the quotation goes on
                self.introduced, self.introduced_by_dash, self.inline_marks = self.stack[-1], True, marks

    def quoting(self, index: int, leaf: Leaf) -> bool:
        """Hold a line of the text an amending provision quotes (AMENDS_WITH) in a quotation of that provision, to
        the mark that closes it: where the quotation opened with a mark, the one that leaves its double marks paired
        (a quoted definition's own "…" inside it does not end it). A section numbered next after the amending law's
        last ends it where no closing mark was printed. False for a line that is not quoted."""
        text, introduced, self.introduced = leaf.text, self.introduced, None
        bare = self.drafting.bare_numbers and not self.unit(leaf).get("level")
        found = self.drafting.section.match(text) or (BARE_SECTION.match(text) if bare else None)
        if found is None and self.drafting.quoted_strictly and self.drafting.worded:
            found = self.drafting.worded.match(
                text
            )  # "Section 2—Section 6 of Act 899 amended": the Act's own
        number = int(re.match(r"\d+", found.group(1)).group(0)) if found else None
        follows = number is not None and bool(self.last_section) and number == self.last_section[0] + 1
        if follows and self.drafting.quoted_strictly and not found.group(1).rstrip(".").isdigit():
            follows = (
                False  # "2A." after the Act's own section 1: a provision it inserts, never its section 2
            )
        if follows and self.quotation is not None and self.quoted_last is not None:
            follows = number != self.quoted_last + 1  # the quoted schedule's own next paragraph ("4.—(1)")
        marked = text.startswith(OPENING_MARKS)
        if (
            self.quotation is not None
            and self.drafting.amends_inline
            and self.drafting.amends_inline.search(text)
        ):
            self.quotation = (
                None  # "(b) by inserting … the following— “(viii) …": the last one's closing mark was lost
            )
            return False
        if self.quotation is not None and self.drafting.clause and self.drafting.clause.match(text):
            self.quotation = None
            return False
        if self.quotation is not None and found is None and self.heads_own_section(index, text):
            self.quotation = (
                None  # the closing mark was not printed, and this line heads the Act's next section
            )
            return False
        if self.quotation is None:
            if introduced is None or (follows and not marked):
                return False
            if not (marked or self.introduced_by_dash):
                return False  # "… a new Section 57." then words of its own
            if self.drafting.quoted_strictly and not (
                marked or self.inline_marks or self.closes_ahead(index)
            ):
                return False  # "… by the addition of the following:" then a list of the Act's own
            count = sum(1 for child in introduced.children if child.kind == "quotation") + 1
            self.quotation = self.add(introduced, "quotation", f"{introduced.locator}__quot_{count}", leaf)
            self.quotation_marked, self.quotation_marks, self.quoted_last = marked, 0, None
            self.quotation_single = text.startswith(("'", "‘"))
            if self.inline_marks:  # opened on the line that introduced it, its mark counted there
                self.quotation_marked, self.quotation_marks = True, self.inline_marks
            self.inline_marks = 0
        elif follows and not marked:
            self.quotation = None  # its closing mark was not printed
            return False
        self.notes_to(self.quotation, False)
        self.hold(self.quotation, index)
        self.quotation_marks += len(DOUBLE_MARKS.findall(text))
        if number is not None:
            self.quoted_last = number
        paired = self.quotation_marks % 2 == (0 if self.quotation_marked else 1)
        if self.drafting.quoted_ends.search(text) and paired:
            self.quotation = None
        elif self.drafting.single_marks and self.quotation_single and SINGLE_QUOTATION_ENDS.search(text):
            self.quotation = None
        elif self.drafting.quoted_strictly and paired and self.closes_inside(text):
            self.issue(
                "warning",
                "quotation_closed_inside",
                leaf,
                "The quoted text ends inside this unit, and the words after its closing mark are the Act's own: "
                "part them into a unit of their own",
            )
            self.quotation = None
        return True

    def heads_own_section(self, index: int, text: str) -> bool:
        """Whether a line inside an open quotation is the heading printed above the Act's own next section
        (Drafting.quoted_strictly, headings_above): a short line with no closing mark, the next line numbered next
        after the Act's last section ("Section 60 of Act 815 amended" above "14. The principal enactment …"). The
        number alone would end the quotation one line late, and leave the section's heading inside it."""
        drafting = self.drafting
        if not (drafting.quoted_strictly and drafting.headings_above and self.last_section):
            return False
        if len(text) > 120 or text.startswith(OPENING_MARKS) or QUOTATION_ENDS.search(text):
            return False
        following = self.next_text(index)
        found = drafting.section.match(following.text) if following else None
        own = found and found.group(1).isdigit() and int(found.group(1)) == self.last_section[0] + 1
        return bool(own) and self.depth_of(self.leaves[index]) is None

    def closes_inside(self, text: str) -> bool:
        """Whether a quoted line closes its quotation before its end (CLOSES_INSIDE) and goes on with words that
        are plainly the Act's own: a provision's opening, or the Gazette date."""
        found = CLOSES_INSIDE.search(text)
        if found is None:
            return False
        after, drafting = found.group("after").strip(), self.drafting
        return bool(
            (drafting.worded and drafting.worded.match(after))
            or drafting.section.match(after)
            or (drafting.certificate and drafting.certificate.match(after))
        )

    def closes_ahead(self, index: int) -> bool:
        """Whether lines from this one on, before the Act's own next section, end with a closing mark that no
        opening mark pairs: the mark of a quotation whose opening mark was not printed."""
        marks = 0
        for leaf in self.leaves[index : index + 400]:
            found = self.drafting.section.match(leaf.text)
            if found and self.last_section and found.group(1).rstrip(".").isdigit():
                if int(found.group(1).rstrip(".")) == self.last_section[0] + 1:
                    return False
            marks += len(DOUBLE_MARKS.findall(leaf.text))
            if marks % 2 and QUOTATION_ENDS.search(leaf.text):
                return True
        return False

    def left_open(self, text: str) -> int:
        """The double marks a line printed from the opening mark after its introducing words
        (Drafting.amends_inline), where they leave the quotation open, else 0: with curly marks, more opened than
        closed; with straight ones, an odd number and no closing mark at the line's end ("… the following—
        "Ministry" means …;"." is closed)."""
        found = self.drafting.amends_inline.search(text) if self.drafting.amends_inline else None
        if found is None or QUOTATION_ENDS.search(text):
            return 0
        rest = text[found.end() - 1 :]
        marks = DOUBLE_MARKS.findall(rest)
        curly = rest.count("“") + rest.count("”")
        if curly:
            return len(marks) if rest.count("“") > rest.count("”") else 0
        return len(marks) if len(marks) % 2 else 0

    def lone_section(self) -> bool:
        """Whether the text is one unnumbered section (Drafting.lone_section): no line opens with a section's
        number (a schedule's "1." counts; the amended Act's quoted "“9. Court of Appeal" does not), and no section
        is open yet."""
        if not self.drafting.lone_section or any(node.kind == "section" for node in self.root.walk()):
            return False
        if self._numbers_sections is None:
            self._numbers_sections = any(
                leaf.role == "text" and self.drafting.section.match(leaf.text) for leaf in self.leaves
            )
        return not self._numbers_sections

    def lfn_chapter(self, index: int, text: str) -> bool:
        """Whether a line before the body is the Act's chapter in a revised edition (Drafting.title_chapter): in the
        Laws of the Federation by default (LFN_CHAPTER, LFN)."""
        following = self.next_text(index)
        return bool(
            self.drafting.title_chapter.match(text)
            and following is not None
            and self.drafting.title_chapter_follows.match(following.text)
        )

    def open_region(self, region: str, kind: str, locator: str, leaf: Leaf) -> Node:
        self.region, self.stack, self.container = region, [], self.root
        self.chapter = self.schedule = self.restart = None
        self.region_node = self.add(self.root, kind, locator, leaf)
        return self.region_node

    def contents_ends(self, leaf: Leaf, unit: dict) -> bool:
        """A long numbered paragraph with a margin note is the body, not a contents entry; so is a
        chapter or part the contents already list, where they follow the enacting words, and, where a
        family's contents end so, any provision, part or chapter they already list."""
        numbered = self.drafting.section.match(leaf.text) or (
            self.drafting.long_decimal_ends_contents and self.decimal(leaf.text)
        )
        if numbered and (
            unit.get("notes") or (self.drafting.long_entry_ends_contents and len(leaf.text) > 150)
        ):
            return True
        if self.listed_first(leaf) and (
            unit.get("notes") or (self.drafting.long_entry_ends_contents and len(leaf.text) > 150)
        ):
            return True
        section = self.drafting.section.match(leaf.text)
        if self.drafting.subsection_ends_contents and section and section.group(2):
            return True
        if self.drafting.long_decimal_ends_contents and self.entry_of(leaf.text) is not None:
            # Contents printed as a table list no entry of their own: the first numbered line after it is the body.
            listed = [child.kind for child in self.region_node.children]
            if "table" in listed and "contents_entry" not in listed:
                return True
        if self.drafting.contents_end_on_repeat:
            entry = self.entry_of(leaf.text)
            recent = self.drafting.recent_repeat_continues
            if entry is not None and recent and entry[2] == "section":
                listed = [e for e in self.region_node.children if e.kind == "contents_entry"]
                if any(e.target == entry[1] for e in listed[max(3, len(listed) - recent) :]):
                    return False
            return entry is not None and any(e.target == entry[1] for e in self.region_node.children)
        if not self.drafting.contents_after_preamble:
            return False
        chapter, part = self.chapter_match(leaf.text), self.drafting.part.match(leaf.text)
        if chapter:
            target = f"chap_{chapter.group(1)}"
        elif part:
            target = self.part_locator(part.group(1), self.listed_chapter)
        else:
            return False
        return any(entry.target == target for entry in self.region_node.children)

    def body_starts(self, text: str, heading_unit: bool) -> bool:
        if heading_unit and self.enacted:  # the first group heading after "PASSED by Parliament …"
            return True
        drafting = self.drafting
        return bool(
            drafting.section.match(text)
            or (drafting.worded is not None and drafting.worded.match(text))  # "Section 1—Application"
            or self.decimal(text)
            or self.part_match(text, heading_unit)
            or self.chapter_match(text)
        )

    def roman(self, text: str) -> re.Match | None:
        """An item's roman number, "(ii)", or where the family prints them so, "ii." (Drafting.dotted_romans)."""
        found = ROMAN.match(text)
        if found is None and self.drafting.dotted_romans:
            dotted = DOTTED_ROMAN.match(text)
            found = dotted if dotted and dotted.group(1) else None
        return found

    def lettered_restart(self) -> bool:
        """Whether the text is divided by lettered headings whose provisions restart their numbering ("A." 1)
        2), "B." 1) …), so that each letter is a part and qualifies them. A text with parts or chapters of its
        own ("PART I"), or whose numbers run on through the letters, keeps lettered headings as cross-headings."""
        if self.lettered_restarts is None:
            texts = [leaf.text for leaf in self.leaves if leaf.role == "text"]
            first = next((i for i, text in enumerate(texts) if LETTERED_PART.match(text)), len(texts))
            ones, after_letter = 0, False  # headings whose first provision is numbered 1 again
            for text in texts[first:]:
                if LETTERED_PART.match(text):
                    after_letter = True
                    continue
                found = self.drafting.section.match(text) or PAREN_SECTION.match(text)
                if found and after_letter:
                    ones += found.group(1) == "1"
                    after_letter = False
            parts = any(self.drafting.part.match(text) or self.chapter_match(text) for text in texts)
            letters = [found.group(1) for text in texts if (found := LETTERED_PART.match(text))]
            distinct = len(letters) == len(set(letters))  # "A." printed twice is a list, not the divisions
            self.lettered_restarts = ones >= 2 and not parts and distinct
        return self.lettered_restarts

    def part_match(self, text: str, heading_unit: bool) -> re.Match | None:
        """A part's heading; where the family letters them, a heading "B. Application for Licence" too."""
        found = self.drafting.part.match(text)
        lettered = self.drafting.lettered_parts and heading_unit and self.region != "schedules"
        if found is None and lettered and self.lettered_restart():
            found = LETTERED_PART.match(text)
        return found

    def chapter_match(self, text: str) -> re.Match | None:
        return CHAPTER.match(text)

    def decimal(self, text: str) -> re.Match | None:
        """A decimal provision's number ("19.6.1."), where the family numbers so."""
        if not self.drafting.decimal:
            return None
        return (DECIMAL_UNSPACED if self.drafting.decimal_unspaced else DECIMAL).match(text)

    def numbered_heading(self, text: str) -> bool:
        """Whether a heading prints the number of a provision or of an item within one ("(d)")."""
        roman = self.roman(text)
        return bool(
            self.drafting.section.match(text)
            or self.decimal(text)
            or SUBSECTION.match(text)
            or LETTER.match(text)
            or (roman and roman.group(1))
        )

    def part_locator(self, number: str, chapter: str | None, word: str = "PART") -> str:
        """part_II; within a chapter where parts restart in each, chap_3__part_A; a rules of court's
        Order, order_5."""
        token = PART_TOKENS.get(word, "part")
        qualified = self.drafting.parts_in_chapters and chapter
        return f"{chapter}__{token}_{number}" if qualified else f"{token}_{number}"

    def entry_of(self, text: str) -> tuple[str, str, str] | None:
        """What a line of the contents lists: its label, the locator it points to, and its kind. A section
        listed under an Order its rules restart in points into that Order (order_5__sec_1)."""
        drafting = self.drafting
        if found := drafting.section.match(text):
            target = f"sec_{found.group(1)}"
            return (
                f"{found.group(1)}.",
                f"{self.listed_part}__{target}" if self.listed_part else target,
                "section",
            )
        if found := self.decimal(text):
            target = f"sec_{found.group(1)}"
            return (
                f"{found.group(1)}.",
                f"{self.listed_part}__{target}" if self.listed_part else target,
                "section",
            )
        if found := drafting.part.match(text):
            word = text.split()[0].upper()
            return (
                f"{word} {found.group(1)}",
                self.part_locator(found.group(1), self.listed_chapter, word),
                "part",
            )
        if found := self.chapter_match(text):
            return f"CHAPTER {found.group(1)}", f"chap_{found.group(1)}", "chapter"
        if found := drafting.schedule.match(text):
            return found.group(0), f"sch_{self.schedule_number(found)}", "schedule"
        return None

    def contents_entry(self, index: int, leaf: Leaf, unit: dict) -> None:
        text, contents = leaf.text, self.region_node
        found = self.entry_of(text)
        self.notes_to(contents, False)
        if not found:
            self.hold(contents, index)
            return
        label, target, kind = found
        if kind == "chapter":
            self.listed_chapter = target
        elif kind == "part":
            restarting = self.drafting.restarting
            self.listed_part = target if restarting and restarting.match(text) else None
        entry = self.add(contents, "contents_entry", f"contents__entry_{len(contents.children) + 1}", leaf)
        entry.label, entry.target = label, target
        self.hold(entry, index)

    def schedule_named(self, text: str, unit: dict) -> bool:
        """Whether a unit names a schedule as the body reads one: in a heading or a centred line."""
        found = self.drafting.schedule.match(text)
        return bool(found) and (unit.get("kind") == "heading" or unit.get("align") == "center")

    def schedule_number(self, found: re.Match) -> str:
        if found.group(1):
            return str(ORDINALS.index(found.group(1).casefold()) + 1)
        return number_of(found.group(2)) if found.group(2) else "1"

    def table(self, index: int, leaf: Leaf) -> None:
        owner = self.stack[-1] if self.stack else self.region_node or self.container
        if leaf.role == "caption":
            self.notes_to(owner, False)
            caption = self.drafting.schedule.match(leaf.text) if self.region != "endmatter" else None
            named = f"sch_{self.schedule_number(caption)}" if caption else None
            if self.drafting.running_heads and self.schedule is not None and named == self.schedule.locator:
                caption = None  # "Appendix 2: …" over each page of its table: Appendix 2 goes on
            if caption:
                owner = self.open_schedule(leaf, caption)
            node = self.add(
                owner, "table", f"{owner.locator}__table_{self.next_number('table:' + owner.locator)}", leaf
            )
            node.heading = leaf.text
            self.hold(node, index)
            self._caption_for = node
            return
        node = getattr(self, "_caption_for", None)
        if (
            node is None
            or self.leaves[node.leaves[0]].unit != leaf.unit
            or self.leaves[node.leaves[0]].page != leaf.page
        ):
            self.notes_to(owner, False)
            node = self.add(
                owner, "table", f"{owner.locator}__table_{self.next_number('table:' + owner.locator)}", leaf
            )
        self._caption_for = None
        self.hold(node, index)

    def open_schedule(self, leaf: Leaf, found: re.Match) -> Node:
        self.region, self.stack, self.chapter, self.region_node = "schedules", [], None, None
        self.restart = None
        self.schedule = self.add(self.root, "schedule", f"sch_{self.schedule_number(found)}", leaf)
        self.schedule.label = found.group(0)
        self.container = self.schedule
        return self.schedule

    def body(self, index: int, leaf: Leaf, unit: dict, heading_unit: bool, awaiting: Node | None) -> None:
        text = leaf.text
        if self.drafting.schedules_heading.match(text):
            self.region, self.stack, self.container, self.chapter = "schedules", [], self.root, None
            self.notes_to(self.root, False)
            self.hold(self.root, index)
            return
        found = self.drafting.schedule.match(text)
        going_on = self.drafting.schedule_continued
        if found and self.schedule is not None and going_on is not None and going_on.match(text):
            owner = self.stack[-1] if self.stack else self.container
            self.notes_to(owner, False)
            self.hold(owner, index)
            return
        line = self.drafting.schedule_line
        if found and (
            heading_unit
            or unit.get("align") == "center"
            or self.region == "schedules"
            or (line is not None and line.match(text))
        ):
            node = self.open_schedule(leaf, found)
            self.notes_to(node, False)
            self.hold(node, index)
            title = (
                text[found.end() :].lstrip(" :.—–-").strip() if self.drafting.schedule_titles_inline else ""
            )
            node.heading = title
            self.awaiting_heading = None if title else node
            return
        if self.drafting.running_heads and heading_unit and self.runs_again(leaf):
            # The instrument's title or the open part's heading again at the head of a page: the provision
            # open goes on through it, and the reviewer is asked to remove it (check_running_heads, for a part).
            if self.root.heading and clean(text).casefold() == clean(self.root.heading).casefold():
                self.issue(
                    "warning",
                    "running_head",
                    leaf,
                    f"“{text[:80]}” repeats the title: a running head to remove?",
                )
            owner = self.stack[-1] if self.stack else self.container
            self.notes_to(owner, False)
            self.hold(owner, index)
            return
        reference = self.drafting.schedule_reference
        if (
            self.region == "schedules"
            and self.schedule is None
            and reference is not None
            and reference.match(text)
        ):
            self.notes_to(self.root, False)
            self.hold(self.root, index)
            return
        if self.region == "schedules" and self.schedule is None:
            self.issue(
                "warning",
                "outside_schedule",
                leaf,
                "Text after the schedules heading but before any schedule",
            )
            self.notes_to(self.root, False)
            self.hold(self.root, index)
            return
        part, chapter = self.part_match(text, heading_unit), self.chapter_match(text)
        if chapter and self.region == "body":
            self.stack, self.restart = [], None
            self.chapter = self.container = self.add(self.root, "chapter", f"chap_{chapter.group(1)}", leaf)
            self.chapter.label, self.chapter.heading = f"CHAPTER {chapter.group(1)}", chapter.group(2).strip()
            self.notes_to(self.chapter, False)
            self.hold(self.chapter, index)
            self.awaiting_heading = None if self.chapter.heading else self.chapter
            return
        if part:
            self.stack = []
            lettered = not self.drafting.part.match(text)  # "B. Application for Licence"
            word = "PART" if lettered else text.split()[0].upper()  # PART, or a rules of court's ORDER
            owner = self.schedule if self.region == "schedules" else self.chapter or self.root
            if self.region == "schedules":
                locator = f"{self.schedule.locator}__{PART_TOKENS.get(word, 'part')}_{part.group(1)}"
            else:
                locator = self.part_locator(
                    part.group(1), self.chapter.locator if self.chapter else None, word
                )
            self.container = self.add(owner, "part", locator, leaf)
            label = f"{part.group(1)}." if lettered else f"{word} {part.group(1)}"
            self.container.label, self.container.heading = label, part.group(2).strip()
            restarting = self.drafting.restarting
            restarts = lettered or bool(restarting and restarting.match(text))
            if (restarting or lettered) and self.region != "schedules":
                self.restart = self.container if restarts else None
                if self.restart is not None:
                    self.last_section = None  # its rules are numbered from 1
            self.notes_to(self.container, False)
            self.hold(self.container, index)
            self.awaiting_heading = None if self.container.heading else self.container
            return
        worded = self.drafting.worded.match(text) if self.drafting.worded and self.region == "body" else None
        if worded:
            self.worded_provision(index, leaf, worded)
            return
        numbered = (
            self.drafting.section.match(text)
            or self.decimal(text)
            or SUBSECTION.match(text)
            or LETTER.match(text)
        )
        if awaiting is not None and not awaiting.heading and not numbered:
            reference = self.drafting.reference
            referred = reference is not None and awaiting.kind == "schedule" and reference.match(text)
            if (
                heading_unit
                or unit.get("align") == "center"
                or (referred and self.drafting.reference_any_unit)
            ):
                if referred:
                    self.awaiting_heading = awaiting  # its title is the next line
                else:
                    awaiting.heading = text  # "PART III" then "LICENSED INDEPENDENT POWER PRODUCERS"
                self.notes_to(awaiting, False)
                self.hold(awaiting, index)
                return
        if heading_unit and self.drafting.numbered_headings and self.numbered_heading(text):
            self.provision(
                index, leaf, unit, heading=True
            )  # "1. Purpose", "19.1. APPLICABILITY", "(d) Surfaces"
            return
        if heading_unit:
            self.plain_heading(index, leaf)
            return
        self.provision(index, leaf, unit)

    def plain_heading(self, index: int, leaf: Leaf) -> None:
        """A heading in the body that numbers nothing: a section's own, one inside a provision, or a cross-heading."""
        following = self.depth_of(self.next_text(index))
        if self.drafting.headings_above and self.region == "body" and following == SECTION_DEPTH:
            self.pending_notes.append(index)  # the section's heading, held by it as a margin note is
            return
        if self.stack and following is not None and following > SECTION_DEPTH:
            # A heading inside a provision ("Committees" before "(7)"): the provision goes on.
            while self.stack and self.stack[-1].depth >= following:
                self.stack.pop()
            owner = self.stack[-1] if self.stack else self.container
        else:
            self.stack, owner = [], self.container  # a cross-heading groups the provisions after it
        self.notes_to(owner, False)
        self.hold(owner, index)

    def worded_provision(self, index: int, leaf: Leaf, found: re.Match) -> None:
        """A provision whose number follows a word, its heading after a dash (GH_WORDED). Where the reading ran
        its first words on after the heading ("Section 3—Determination by High Court. Subject to …"), the
        heading is the words to the first full stop, and the rest stay the provision's words."""
        label = f"{found.group(1)}."
        node = self.open_provision(SECTION_DEPTH, label, leaf, False)
        rest = found.group(2).strip()
        listed = self.listed_heading(node.locator)  # "Regulations", from "7. Regulations" in the contents
        if listed and rest.casefold().startswith(listed.casefold()):
            node.heading = rest[: len(listed)]  # "Regulations The Minister may, …"
        else:
            heading, _, words = rest.partition(". ")
            node.heading = (heading if words else rest).rstrip(" .").strip()
        self.notes_to(node, heading=True)
        self.hold(node, index)
        self.check_order(leaf, label)

    def listed_heading(self, locator: str) -> str | None:
        """The heading the contents list gives the provision at ``locator``, its words after the number."""
        for node in self.root.walk():
            if node.kind == "contents_entry" and node.target == locator and node.leaves:
                words = self.leaves[node.leaves[0]].text[len(node.label) :].strip(" .—–-")
                return words.rstrip(".").strip() or None
        return None

    def next_text(self, index: int) -> Leaf | None:
        for leaf in self.leaves[index + 1 :]:
            if leaf.role == "text":
                return leaf
            if leaf.role != "note":
                return None
        return None

    def depth_of(self, leaf: Leaf | None) -> float | None:
        if leaf is None:
            return None
        level = self.unit(leaf).get("level")
        if self.drafting.section.match(leaf.text) or self.decimal(leaf.text):
            return SECTION_DEPTH if level is None else level
        if SUBSECTION.match(leaf.text) or LETTER.match(leaf.text) or self.roman(leaf.text):
            return (
                (SUBSECTION_DEPTH if SUBSECTION.match(leaf.text) else PARAGRAPH_DEPTH)
                if level is None
                else level
            )
        return None

    def build(self) -> None:
        super().build()
        self.check_provisions()
        if self.drafting.unbroken:
            self.check_missing()
        if self.drafting.listed_numbers:
            self.check_listed()
        for node in self.root.walk():
            if node.kind == "contents_entry" and node.target not in self.locators:
                self.issue(
                    "warning",
                    "contents_unmatched",
                    self.leaves[node.leaves[0]],
                    f"The contents list has {node.label}, but the text has no {node.target}",
                )

    def check_missing(self) -> None:
        for node, message in missing_sections(self.root):
            leaf = self.leaves[min(i for held in node.walk() for i in held.leaves)]
            self.issue("warning", "sections_missing", leaf, message)

    def check_provisions(self) -> None:
        """A text that prints numbered lines but in which no provision was found: its numbering is one these
        rules do not read (or a label is missing), and it would publish without provision addresses. A letter
        that numbers nothing raises nothing."""
        if any(node.kind == "section" for node in self.root.walk()):
            return
        first = next((leaf for leaf in self.leaves if leaf.role == "text"), None)
        if self.drafting.provisions_required and first is not None:
            self.issue(
                "error",
                "provisions_missing",
                first,
                "No section was found, though texts of this kind always print them: a page or the numbers may be "
                "missing from the reading, or the text is not what its type says (a Bill, a letter, a book)",
            )
        numbered = [leaf for leaf in self.leaves if leaf.role == "text" and PRINTED_NUMBER.match(leaf.text)]
        if len(numbered) >= 2:
            self.issue(
                "warning",
                "no_provisions",
                numbered[0],
                f"No provisions found, though {len(numbered)} lines start with a number (“{numbered[0].text[:24]}…”): "
                "these rules may not read its numbering, or a number is missing (a letter with a list needs none)",
            )

    def provision(self, index: int, leaf: Leaf, unit: dict, heading: bool = False) -> None:
        """A numbered unit opens the provision its number names; with ``heading``, a heading printing
        that number, whose words after it are the provision's heading."""
        text, level = leaf.text, unit.get("level")
        in_schedule = self.region == "schedules"
        if unit.get("marker") and NUMBERED.match(clean(unit.get("text") or "")):
            self.issue(
                "warning",
                "two_numbers",
                leaf,
                f"“{text[:24]}…” has two numbers in a row: the restored number may be in the wrong place",
            )
        section = self.drafting.section.match(text)
        if section is None and self.drafting.lettered_parts and self.lettered_restart():
            section = PAREN_SECTION.match(text)  # "1)" under "B. Application for Licence"
        if section is None and level in (None, 0) and not in_schedule:
            section = self.bare_section(text)  # "148—(1) …", "262 The National Committee …"
            if section is None:
                section = self.listed_section(leaf)  # "12-(1) …", "15 - A certificate …", "18: (1) …"
        elif section is not None and isinstance(level, int) and level >= 1 and not in_schedule:
            self.indented_section(leaf, section)
        elif section is None and isinstance(level, int) and level >= 1 and not in_schedule:
            if indented := self.listed_line(leaf):
                self.indented_section(leaf, indented)
        if heading and section and not in_schedule and self.late_heading(index, leaf, section):
            return
        decimal = None if section or level not in (None, 0) else self.decimal(text)
        words, at = None, 0  # a margin note the reading kept before the number, and where the number is
        if (
            not (section or decimal or heading or in_schedule)
            and level in (None, 0)
            and self.drafting.margin_words
        ):
            words = self.margin_note(text)
            section, decimal = self.next_numbered(text[words.end() :]) if words else (None, None)
            words, at = (words, words.end()) if section or decimal else (None, 0)
        definition = self.drafting.definition.match(text) if not in_schedule else None
        if section:
            after = at + section.end(1)
            closer = ")" if text[after : after + 1] == ")" else "."  # "1)" as printed
            depth, label, printed = SECTION_DEPTH, f"{section.group(1)}{closer}", at + section.end(1)
        elif decimal:
            depth, label, printed = SECTION_DEPTH, decimal.group(0), at + decimal.end(1)
        elif SUBSECTION.match(text):
            depth, label = SUBSECTION_DEPTH, SUBSECTION.match(text).group(0)
            printed = len(label)
        elif LETTER.match(text) or (self.roman(text) and self.roman(text).group(1)):
            depth, label = self.letter_or_roman(text, index)
            printed = len(label)
        else:
            depth, label, printed = None, "", 0
        if level is not None and isinstance(level, int):
            if label and depth != level:
                section = None  # the reviewer's level decides: "(b)" at level 3 is a sub-paragraph
            depth = level if label else depth
        if not label:
            if definition:
                self.open_definition(index, leaf, definition)
                return
            self.unnumbered(index, leaf, level)
            return
        if decimal:
            node = self.open_decimal(decimal.group(1), label, leaf, in_schedule)
        elif not section and level is None and self.decimals.intersection(map(id, self.stack)):
            node = self.open_item(label, leaf, in_schedule)
        else:
            node = self.open_provision(depth, label, leaf, in_schedule)
        if heading:  # "1. Purpose", "19.1. APPLICABILITY", "(d) Records"
            node.heading = text[printed:].lstrip(" .:—–-").strip()
        if words:  # "Interpretation 1. In these …", "Records. 4.2.1.6.—(a) …"
            node.heading = node.heading or words.group(1)
            self.issue(
                "warning",
                "margin_note_in_words",
                leaf,
                f"“{words.group(1)[:60]}” before {label} is read as its margin note: make it one if it is",
            )
        self.notes_to(node, heading=depth == SECTION_DEPTH and not in_schedule)
        if (
            section and section.group(2) and level in (None, 0) and not heading
        ):  # "5. (1) There is established…"
            child = self.open_provision(SUBSECTION_DEPTH, section.group(2), leaf, in_schedule)
            child.trim[index] = len(text[: at + section.start(2)].encode())
            node.opens_at = leaf.start
            node = child
        item = DECIMAL_ITEM.match(text, at + decimal.end()) if decimal and not heading else None
        if item:  # "4.2.1.6.—(a) The operator …"
            child = self.open_item(item.group(1), leaf, in_schedule)
            child.trim[index] = len(text[: item.start(1)].encode())
            node.opens_at = leaf.start
            node = child
        self.hold(node, index)
        if depth == SECTION_DEPTH and not in_schedule and not decimal:
            self.check_order(leaf, label)

    def late_heading(self, index: int, leaf: Leaf, section: re.Match) -> bool:
        """Whether a numbered heading is the open section's own, printed late (Drafting.late_headings): the same
        number, no heading yet, opened at most LATE lines before. Then it becomes that section's heading."""
        if not self.drafting.late_headings:
            return False
        open_ = next((node for node in reversed(self.stack) if node.kind == "section"), None)
        held = [i for node in open_.walk() for i in node.leaves] if open_ is not None else []
        if not held or open_.heading or index - min(held) > LATE:
            return False
        if number_of(open_.label) != section.group(1):
            return False
        open_.heading = leaf.text[section.end(1) :].lstrip(" .:—–-").strip()
        self.notes_to(open_, False)
        self.hold(open_, index)
        return True

    def open_decimal(self, number: str, label: str, leaf: Leaf, in_schedule: bool) -> Node:
        """A decimal provision ("19.6.1."), within the open one its number extends ("19.6"), else at the top
        of its part, chapter or schedule. It is cited by its own number, so its locator is its number alone
        (sec_19.6.1, or within a schedule sch_2__para_8.1, within an Order order_5__sec_1.2)."""
        while self.stack and not number.startswith(number_of(self.stack[-1].label) + "."):
            self.stack.pop()
        parent = self.stack[-1] if self.stack else self.container
        kind, token = ("paragraph", "para") if in_schedule else ("section", "sec")
        own = f"{token}_{number}"  # its number as printed, dots and all: sec_19.6.1
        within = self.container if in_schedule else self.restart
        node = self.add(
            parent,
            kind,
            f"{within.locator}__{own}" if within else own,
            leaf,
            label=label,
            depth=SECTION_DEPTH,
        )
        self.stack.append(node)
        self.decimals.add(id(node))
        self.last_decimal = tuple(int(n) for n in number.split("."))
        return node

    def margin_note(self, text: str) -> re.Match | None:
        return margin_note(text)

    def next_numbered(self, rest: str) -> tuple[re.Match | None, re.Match | None]:
        """The section's or decimal provision's number that ``rest`` opens with, when it comes next: a section
        a few after the last (the reading may lose some), a decimal one a few after the last at its level, or
        the first within it ("4.2.1.6" after "4.2.1.5", "4.2.2" after "4.2.1.5", "4.2.1.5.1")."""
        found = self.drafting.section.match(rest)
        if found:
            value, last = int(re.match(r"\d+", found.group(1)).group(0)), self.last_section
            ahead = self.drafting.margin_words_ahead
            follows = 0 < value - last[0] <= (ahead or AHEAD) if last else 0 < value <= (ahead or 1)
            return (found, None) if follows else (None, None)
        found = self.decimal(rest)
        if not found:
            return None, None
        new, last = tuple(int(n) for n in found.group(1).split(".")), self.last_decimal
        if last is None:
            follows = new[-1] == 1
        elif len(new) <= len(last):
            follows = new[:-1] == last[: len(new) - 1] and 0 < new[-1] - last[len(new) - 1] <= AHEAD
        else:
            follows = len(new) == len(last) + 1 and new[:-1] == last and new[-1] == 1
        return (None, found) if follows else (None, None)

    def bare_section(self, text: str) -> re.Match | None:
        """The section a number printed without its period opens (BARE_SECTION), where the family prints such
        numbers and the number is the one expected next: a few after the last section (the reading may lose
        some), or 1 before any. A figure opening a line of words ("25 per cent …", "2007 ACT NO. 29") is none."""
        if not self.drafting.bare_numbers or self.region != "body":
            return None
        found = BARE_SECTION.match(text)
        if not found:
            return None
        value, last = int(re.match(r"\d+", found.group(1)).group(0)), self.last_section
        return found if (0 < value - last[0] <= AHEAD if last else value == 1) else None

    @staticmethod
    def section_key(number: str) -> tuple[int, int, str]:
        """A section's number in the order an Act prints them: 12, 12A, 12B, 13."""
        found = re.match(r"(\d+)([A-Z]*)", number)
        return int(found.group(1)), len(found.group(2)), found.group(2)

    def listed_keys(self) -> set[tuple[int, int, str]]:
        """The sections the contents list, a line that lost its full stop included (BARE_ENTRY), as far as the first
        schedule they list: the numbers under a schedule are its paragraphs'."""
        found: list[
            tuple[int, str | None]
        ] = []  # each line's place, and the section it lists (None: a schedule)
        for contents in (n for n in self.root.walk() if n.kind == "contents"):
            for node in contents.walk():
                if node.kind == "contents_entry":
                    target = node.target or ""
                    if target.startswith("sch_"):
                        found.append((node.leaves[0], None))
                    elif section := re.match(r"sec_(\d{1,3}[A-Z]{0,2})$", target):
                        found.append((node.leaves[0], section.group(1)))
                else:
                    lines = ((i, BARE_ENTRY.match(self.leaves[i].text)) for i in node.leaves)
                    found += [(i, line.group(1)) for i, line in lines if line]
        end = min((i for i, number in found if number is None), default=len(self.leaves))
        return {self.section_key(number) for i, number in found if number is not None and i < end}

    def listed_line(self, leaf: Leaf) -> re.Match | None:
        """A line that opens with a number printed with a hyphen or a colon, where the family reads them."""
        if not self.drafting.listed_numbers or leaf.role != "text":
            return None
        return LISTED_SECTION.match(leaf.text)

    def listed_first(self, leaf: Leaf) -> bool:
        """Whether a line opens the body as section 1 so printed ("1 - (1) …"), in an Act with no part before it."""
        found = self.listed_line(leaf)
        return bool(
            found
            and found.group(1) == "1"
            and self.unit(leaf).get("kind") != "heading"
            and self.unit(leaf).get("level") in (None, 0)
            and self.section_key("1") in self.listed_keys()
        )

    def listed_section(self, leaf: Leaf) -> re.Match | None:
        """The section a number printed with a hyphen or a colon opens: the next one the contents list after the last
        section opened, and no other, so that a page out of its place opens nothing (check_listed says so)."""
        found = self.listed_line(leaf) if self.region == "body" else None
        if not found:
            return None
        key, listed = self.section_key(found.group(1)), self.listed_keys()
        last = self.section_key(self.last_section[1]) if self.last_section else None
        expected = min((k for k in listed if k > last), default=None) if last else self.section_key("1")
        if key not in listed or key != expected:
            return None
        self.listed_opened.append((f"sec_{slug(found.group(1))}", leaf))
        return found

    def opens(self, node: Node, locator: str, index: int) -> bool:
        """Whether a line is the one that opened the section at ``locator``, whichever rule read its number ("3—(1)").
        The margin notes beside a line are read before it, and open nothing."""
        while node is not None and node.locator != locator:
            node = node.parent
        if node is None:
            return False
        lines = (i for held in node.walk() for i in held.leaves if self.leaves[i].role == "text")
        return min(lines, default=-1) == index

    def check_listed(self) -> None:
        """Errors for the lines LISTED_SECTION matches that did not settle: a section the contents list that no line
        opened, its words read into another provision, or one numbered again after such a line opened it. A heading
        opens no section in these families, and is none."""
        listed, openers = self.listed_keys(), dict(self.listed_opened)
        again = {locator for locator in openers if f"{locator}_2" in self.locators}
        for node in self.root.walk():
            above, kinds, inside = node, set(), set()
            while above is not None:
                kinds.add(above.kind)
                inside.add(above.locator)
                above = above.parent
            if kinds & {"contents", "schedule", "notice"}:
                continue
            for index in node.leaves:
                leaf = self.leaves[index]
                found, unit = self.listed_line(leaf), self.unit(leaf)
                if not found or unit.get("kind") == "heading" or unit.get("level") not in (None, 0):
                    continue
                locator = f"sec_{slug(found.group(1))}"
                if locator not in self.locators:
                    if self.section_key(found.group(1)) in listed:
                        self.issue(
                            "error",
                            "section_out_of_place",
                            leaf,
                            f"“{leaf.text[:24]}…” opens section {found.group(1)}, which the contents list, but it was "
                            "not the next one due: the pages may be out of order, a section before it may be missing, "
                            "or a quotation may have lost its closing mark",
                        )
                elif "quotation" in kinds or openers.get(locator) is leaf or self.opens(node, locator, index):
                    continue
                elif locator in openers:
                    again.add(locator)
                elif locator in inside and found.group(2):  # "3 - (1) …" read into the "3." just before it
                    openers[locator] = leaf
                    again.add(locator)
        for locator in sorted(again):
            leaf = openers[locator]
            self.issue(
                "error",
                "section_numbered_again",
                leaf,
                f"“{leaf.text[:24]}…”: {locator} is numbered twice, and one of the two may be a note or quoted text",
            )

    def indented_section(self, leaf: Leaf, section: re.Match) -> None:
        """Warn of a section's number on an indented line where it is the next section and the contents list it:
        the reviewer's level decides, so it is read within the section before (an amending law's quoted
        section is printed so), but an indent set by mistake loses the section ("122.—(1)" at level 1)."""
        value, last = int(re.match(r"\d+", section.group(1)).group(0)), self.last_section
        if not (last and value == last[0] + 1):
            return
        target = f"sec_{section.group(1)}"
        if any(node.kind == "contents_entry" and node.target == target for node in self.root.walk()):
            self.issue(
                "warning",
                "section_indented",
                leaf,
                f"“{leaf.text[:24]}…” is indented, so it is read within section {last[1].rstrip('.)')}: "
                f"if it opens section {section.group(1)}, set its indent to none",
            )

    def open_item(self, label: str, leaf: Leaf, in_schedule: bool) -> Node:
        """An item below a decimal provision, nested as the text first prints them: Nig.CARs number
        "4.2.1 (h) … (1) …" and "4.3.1 (iv) … (a) …" alike, so an item of the style of one open opens
        beside it, and an item of a new style within the innermost one (sec_4.2.1__para_h__subsec_1)."""
        style = self.item_style(label)
        base = max(n for n, node in enumerate(self.stack) if id(node) in self.decimals)
        for n in range(len(self.stack) - 1, base, -1):
            if self.item_style(self.stack[n].label, self.stack[n]) == style:
                del self.stack[n:]
                break
        parent = self.stack[-1]
        kind = (
            "subparagraph"
            if in_schedule
            else {"number": "subsection", "letter": "paragraph"}.get(style, "subparagraph")
        )
        own = f"{BODY_TOKENS[kind]}_{slug(number_of(label))}"
        node = self.add(parent, kind, f"{parent.locator}__{own}", leaf, label=label, depth=parent.depth + 1)
        self.stack.append(node)
        return node

    def item_style(self, label: str, node: Node | None = None) -> str:
        """An item's numbering: "number" (1), "letter" (a) or "roman" (i); "(i)" after an open "(h)" is a
        letter, as is an open item's own kind."""
        if node is not None and node.kind in ("subsection", "paragraph"):
            return "number" if node.kind == "subsection" else "letter"
        if SUBSECTION.match(label):
            return "number"
        letter, roman = LETTER.match(label), self.roman(label)
        if letter and not (roman and roman.group(1)):
            return "letter"
        if node is not None:  # an open item in a schedule: by its printed number alone
            return "roman"
        previous = next((n for n in reversed(self.stack) if n.kind == "paragraph" and n.label), None)
        before = number_of(previous.label) if previous is not None else ""
        if letter and len(before) == len(letter.group(1)) and chr(ord(before[-1]) + 1) == letter.group(1)[-1]:
            return "letter"
        return "roman"

    def runs_again(self, leaf: Leaf) -> bool:
        """Whether a heading in the body prints the instrument's title, or the open part's heading on a later
        page: a running head the reading kept (Drafting.running_heads)."""
        printed = clean(leaf.text).casefold()
        if self.root.heading and printed == clean(self.root.heading).casefold():
            return True
        part = self.container if self.container.kind == "part" else None
        first = self.leaves[part.leaves[0]] if part is not None and part.leaves else None
        return first is not None and first.page != leaf.page and clean(first.text).casefold() == printed

    def letter_or_roman(self, text: str, index: int) -> tuple[int, str]:
        """(i), (v) and (x) are letters only when they continue a run of letters: (h) then (i); and, where the
        family reads them so (Drafting.romans_by_neighbours), when the items around them say so too."""
        letter, roman = LETTER.match(text), self.roman(text)
        if self.drafting.romans_by_neighbours and letter and letter.group(1) in SINGLE_ROMANS:
            if self.romans is None:
                self.romans = roman_items([leaf.text if leaf.role == "text" else "" for leaf in self.leaves])
            if index in self.romans:
                return SUBPARAGRAPH_DEPTH, letter.group(0)
            return PARAGRAPH_DEPTH, letter.group(0)
        if not (roman and roman.group(1)):
            return PARAGRAPH_DEPTH, letter.group(0)
        if letter:
            previous = next((n for n in reversed(self.stack) if n.depth == PARAGRAPH_DEPTH), None)
            if previous is not None:
                before = number_of(previous.label)
                if (
                    len(before) == len(letter.group(1))
                    and before[-1:]
                    and chr(ord(before[-1]) + 1) == letter.group(1)[-1]
                ):
                    return PARAGRAPH_DEPTH, letter.group(0)
        return SUBPARAGRAPH_DEPTH, roman.group(0)

    def open_provision(self, depth: float, label: str, leaf: Leaf, in_schedule: bool) -> Node:
        while self.stack and self.stack[-1].depth >= depth:
            self.stack.pop()
        parent = self.stack[-1] if self.stack else self.container
        if in_schedule:
            kind = "paragraph" if depth == SECTION_DEPTH else "subparagraph"
            token = "para" if depth == SECTION_DEPTH else "subpara"
        else:
            kind = BODY_KINDS[int(depth)]
            token = BODY_TOKENS[kind]
        own = f"{token}_{slug(number_of(label))}"
        qualified = kind == "section" or parent.kind in ("document", "part", "chapter")
        locator = own if qualified and not in_schedule else f"{parent.locator}__{own}"
        if qualified and not in_schedule and self.restart is not None:
            locator = f"{self.restart.locator}__{own}"  # an Order's rule: order_5__sec_1
        if not qualified and parent.kind in ("document", "part", "chapter") and not in_schedule:
            self.issue("warning", "outside_section", leaf, f"{label} is outside any section")
        node = self.add(parent, kind, locator, leaf, label=label, depth=depth)
        self.stack.append(node)
        return node

    def open_definition(self, index: int, leaf: Leaf, found: re.Match) -> None:
        while self.stack and self.stack[-1].depth >= DEFINITION_DEPTH:
            self.stack.pop()
        parent = self.stack[-1] if self.stack else self.container
        node = self.add(
            parent,
            "definition",
            f"{parent.locator}__def_{slug(found.group(1))}",
            leaf,
            label=found.group(1),
            depth=DEFINITION_DEPTH,
        )
        self.stack.append(node)
        self.notes_to(node, False)
        self.hold(node, index)

    def unnumbered(self, index: int, leaf: Leaf, level) -> None:
        """Provisos and closing words: within the open provision at the reviewer's level, else the
        innermost one."""
        if isinstance(level, int):
            while self.stack and self.stack[-1].depth > level:
                self.stack.pop()
        owner = self.stack[-1] if self.stack else self.container
        self.notes_to(owner, False)
        self.hold(owner, index)

    def check_order(self, leaf: Leaf, label: str) -> None:
        digits = re.match(r"\d+", label)
        if not digits:
            return
        current = (int(digits.group(0)), label)
        if self.last_section and current[0] < self.last_section[0]:
            self.issue(
                "warning", "section_order", leaf, f"Section {label} follows section {self.last_section[1]}"
            )
        self.last_section = current


# --- regulators' guidance: ug-guidance-1, za-guidance-1, tz-guidance-1, rw-guidance-1 ------------------

# "CHAPTER ONE", "Chapter 2:", beside "CHAPTER II".
GUIDANCE_CHAPTER = re.compile(
    rf"^(?:CHAPTER|Chapter)\s+([IVXLC]+|\d+|(?i:{GH_PART_NUMBERS}))\b(?!\s+[a-z(])\s*[—–:.-]?\s*(.*)$", re.S
)
# An item's label, in any of the ways guidance prints it: "1.", "1)", "(1)", "a)", "(a)", "a.", "ii.", "(ii)".
GUIDANCE_ITEM = re.compile(r"^(?P<open>\()?(?P<n>\d{1,3}|[a-z]{1,2}|[ivx]{1,5})(?P<close>[.)])(?=\s)")
# "IV. APPLICATION AND PROPORTIONALITY", "A. Board Charter": headings that number sections in roman numerals, and
# the items under them in capital letters.
GUIDANCE_ROMAN = re.compile(r"^([IVXL]{1,6})\.\s+(?=\S)")
GUIDANCE_DASHED = re.compile(r"^(\d{1,3})\s?[-–—]\s+(?=\S)")  # "81- The Board shall receive …", under them
GUIDANCE_CAPITAL = re.compile(r"^([A-Z])\.\s+(?=\S)")
# A contents line's leaders to its page number, never a blank to fill ("on the ......... 2021.").
DOTS = re.compile(r"(?:\.{4,}|…{2,}|(?:\. ){4,})[.\s]*(?:\d{1,3}|[ivxl]{1,6})?\s*$")
ENTRIES = re.compile(
    r"(?:^|\s)\d{1,2}(?:\.\d{1,2})*\.?\s+[A-Z]"
)  # "1. Introduction 1 2. Records of … 2 3. Duties …"
WORDS = 150  # more characters than a contents entry prints


# A margin note that prints a number of its own: "Amendment of regulation 10 5. The principal Regulations …",
# "Citation GN. No. 379 of 2022 1. These Regulations …".
TZ_MARGIN = re.compile(
    r"^((?:Amendment|Addition|Deletion|Repeal|Revocation|Citation|Interpretation)\b[^“”\"]{0,90}?)\s+"
    r"(?=\d{1,3}\.\s*[-–—]?\s*(?:\(1\)|[A-Z]))"
)


class TanzaniaBuilder(ActBuilder):
    """Regulations that print the powers they are made under twice: above the arrangement, which often has no
    heading of its own, and again over the first provision, where the arrangement ends."""

    def unheaded_contents(self) -> int:
        """The first part or numbered line under the powers printed first, where they are printed again."""
        powers = [
            index
            for index, leaf in enumerate(self.leaves)
            if leaf.role == "text" and leaf.text.startswith("(") and self.drafting.preamble.match(leaf.text)
        ]
        self.first_powers = -1
        if len(powers) < 2:
            return super().unheaded_contents()
        between = [
            (i, self.leaves[i].text) for i in range(powers[0] + 1, powers[1]) if self.leaves[i].role == "text"
        ]
        opens = (self.drafting.section, self.drafting.part)
        entries = [i for i, text in between if any(pattern.match(text) for pattern in opens)]
        if len(entries) < 3 or any(len(text) > 300 for _, text in between):
            return -1
        self.first_powers = powers[0]
        return -1 if any(self.drafting.contents.match(text) for _, text in between) else entries[0]

    def place(self, index: int, leaf: Leaf) -> None:
        if index == self.first_powers:  # above the arrangement: front matter, not yet the preamble
            self.titles.add(index)
            self.notes_to(self.root, False)
            self.hold(self.root, index)
            return
        super().place(index, leaf)

    def margin_note(self, text: str) -> re.Match | None:
        return super().margin_note(text) or TZ_MARGIN.match(text)

    def body_starts(self, text: str, heading_unit: bool) -> bool:
        """The first regulation too with its margin note in its words ("Citation GN. No. 379 of 2022 1. …")."""
        note = self.margin_note(text) if self.region == "preamble" and not heading_unit else None
        return super().body_starts(text, heading_unit) or (
            note is not None and self.next_numbered(text[note.end() :])[0] is not None
        )


class GuidanceBuilder(ActBuilder):
    """Guidelines, directives and circulars. They number as Ghana's guidance does, and print besides: lists numbered
    "1.", "2." inside a section whose own number is in its heading; a list's items in any style, nested by the
    style alone; contents with no heading, or after a covering letter; and contents read as a table or as one
    paragraph, which only the text after them ends. The text itself says which of these it prints."""

    def __init__(self, serialized: Serialized, units: dict, drafting: Drafting):
        super().__init__(serialized, units, drafting)
        self.styles: dict[int, tuple[str, str]] = {}  # an open item's style, by id
        # How many lists of each class a provision has printed, by its id.
        self.lists: dict[tuple[int, str], int] = {}
        self.at = -1
        texts = [leaf.text if leaf.role == "text" else "" for leaf in self.leaves]
        headings = [
            text for text, leaf in zip(texts, self.leaves, strict=True) if text and self.is_heading(leaf)
        ]
        numbered = sum(1 for text in headings if drafting.section.match(text) or self.decimal(text))
        self.roman_sections = self.sections_in_romans(headings)
        self.last_roman = 0
        self.numbers_in_headings = numbered >= 3 or self.roman_sections
        self.contents_start = self.contents_heading(texts)
        self.unheaded, self.unheaded_end = (-1, -1) if self.contents_start >= 0 else self.unheaded_run(texts)

    def is_heading(self, leaf: Leaf) -> bool:
        return self.unit(leaf).get("kind") == "heading"

    def chapter_match(self, text: str) -> re.Match | None:
        return GUIDANCE_CHAPTER.match(text)

    @staticmethod
    def sections_in_romans(headings: list[str]) -> bool:
        """Whether the headings number the sections "I.", "II.", "III.", "IV." in order, and no part does."""
        expected = 1
        for text in headings:
            found = GUIDANCE_ROMAN.match(text)
            if (
                found
                and expected <= len(ROMAN_NUMERALS)
                and found.group(1).casefold() == ROMAN_NUMERALS[expected - 1]
            ):
                expected += 1
        return expected > 4

    def roman_section(self, text: str) -> re.Match | None:
        """The next section of a text that numbers them in roman numerals; "I." after "H." is a letter."""
        found = (
            GUIDANCE_ROMAN.match(text)
            if self.roman_sections and self.is_heading(self.leaves[self.at])
            else None
        )
        if found and found.group(1).casefold() in ROMAN_NUMERALS[self.last_roman : self.last_roman + 2]:
            return found
        return None

    def body_starts(self, text: str, heading_unit: bool) -> bool:
        if self.roman_sections:
            return bool(
                self.roman_section(text) or self.part_match(text, heading_unit) or self.chapter_match(text)
            )
        return super().body_starts(text, heading_unit)

    def entry_of(self, text: str) -> tuple[str, str, str] | None:
        if roman := self.roman_section(text):
            return f"{roman.group(1)}.", f"sec_{slug(roman.group(1))}", "section"
        return super().entry_of(text)

    # The contents.

    def contents_heading(self, texts: list[str]) -> int:
        """The leaf the contents' heading is, within the text's first third or first twelve pages; else -1. What is
        printed before it, a covering letter's numbered paragraphs too, is front matter."""
        last = max((leaf.page for leaf in self.leaves), default=0)
        for index, text in enumerate(texts):
            if self.leaves[index].page > max(6, min(12, last // 3)):
                return -1
            if text and self.drafting.contents.match(text):
                before = sum(1 for t in texts[:index] if self.drafting.section.match(t) or self.decimal(t))
                return index if before <= 15 else -1
        return -1

    def unheaded_run(self, texts: list[str]) -> tuple[int, int]:
        """Where contents with no heading begin and end: at least three short numbered lines, after which the title or
        a part they list is printed again, with no line as long as a provision's words among them."""
        first = next((i for i, text in enumerate(texts) if text and self.entry_of(text)), None)
        if first is None:
            return -1, -1
        known = {clean(text).casefold() for text in texts[:first] if text and len(text) > 8}
        numbered = 0
        for index in range(first, len(texts)):
            text, printed = texts[index], clean(texts[index]).casefold()
            if len(text) > WORDS and not DOTS.search(text):
                return -1, -1
            if numbered >= 3 and printed in known:
                return first, index
            entry = self.entry_of(text) if text else None
            if entry:
                numbered += entry[2] == "section"
                if entry[2] in ("part", "chapter"):
                    known.add(printed)
        return -1, -1

    def leaders_near(self, index: int) -> bool:
        """Whether this line or one of the next five prints a contents entry's leaders ("Scope ........ 4")."""
        return any(DOTS.search(leaf.text) for leaf in self.leaves[index : index + 6] if leaf.role == "text")

    def words_follow(self, index: int) -> bool:
        """Whether the next line is a provision's words: long, with no contents leaders, and no entry itself."""
        following = self.next_text(index)
        return (
            following is not None and len(following.text) > WORDS and not DOTS.search(following.text)
            and not self.entry_of(following.text) and not self.is_heading(following)
        )  # fmt: skip

    def contents_ends(self, leaf: Leaf, unit: dict) -> bool:
        text, heading = leaf.text, self.is_heading(leaf)
        if self.unheaded_end >= 0 or self.leaders_near(self.at):
            return False
        entry, contents = self.entry_of(text), self.region_node
        held = [self.leaves[i] for i in contents.leaves]
        # Contents read as a table or as one paragraph, which list no entry of their own.
        whole = any(child.kind == "table" for child in contents.children) or any(
            len(h.text) > WORDS for h in held
        )
        if entry is None:  # "FOREWORD", "ACRONYMS"
            return heading and (
                (whole and leaf.page > held[0].page)
                or (len(held) + len(contents.children) > 1 and self.words_follow(self.at))
            )
        listed = [child for child in contents.children if child.kind == "contents_entry"]
        targets = [child.target for child in listed]
        if entry[1] in targets and (heading or entry[1] not in targets[-3:]):
            return True
        if len(contents.leaves) == 1 and not listed and len(ENTRIES.findall(text)) >= 3:
            return False  # every entry in one paragraph, under the contents' heading
        if len(text) > WORDS or self.words_follow(self.at):
            return True
        leaders = any(DOTS.search(self.leaves[child.leaves[0]].text) for child in listed)
        if heading and leaders:  # the contents print leaders to the page numbers, and this heading none
            return True
        # After contents read whole, the first numbered heading is the body's, unless the text prints it again
        # ("PART I—PRELIMINARY", then the entries whose numbers the reading kept).
        again = any(
            later.role == "text" and (found := self.entry_of(later.text)) and found[1] == entry[1]
            and (entry[2] != "section" or slug(later.text) == slug(text))
            for later in self.leaves[self.at + 1 :]
        )  # fmt: skip
        return heading and not listed and not again and whole

    def place(self, index: int, leaf: Leaf) -> None:
        self.at = index
        if leaf.role == "text":
            if self.region == "front" and index < self.contents_start:
                if not self.root.heading and self.is_heading(leaf):
                    self.root.heading = leaf.text
                self.notes_to(self.root, False)
                self.hold(self.root, index)
                return
            ends = index == self.unheaded_end or (
                self.region == "contents" and self.contents_ends(leaf, self.unit(leaf))
            )
            if self.region == "contents" and ends:
                self.region, self.region_node = "front", None
                self.contents_start = self.unheaded = self.unheaded_end = -1
        super().place(index, leaf)

    # Sections and the items inside them.

    def label_of(self, text: str) -> tuple[str, str, str] | None:
        """An item's label as printed, its number, and its punctuation ("(" ")", ")" or ".")."""
        if self.roman_sections and (capital := GUIDANCE_CAPITAL.match(text)):
            return capital.group(0).rstrip(), capital.group(1), "A."
        if self.roman_sections and (dashed := GUIDANCE_DASHED.match(text)):
            return dashed.group(0).rstrip(), dashed.group(1), "-"
        found = GUIDANCE_ITEM.match(text)
        if not found or (found["open"] and found["close"] == "."):
            return None
        return found.group(0), found["n"], f"{found['open'] or ''}{found['close']}"

    def numbered_heading(self, text: str) -> bool:
        return (
            super().numbered_heading(text)
            or self.label_of(text) is not None
            or (self.region == "body" and self.roman_section(text) is not None)
        )

    def plain_heading(self, index: int, leaf: Leaf) -> None:
        """Where the sections' numbers are in their headings, a heading without one is inside the open section."""
        if self.numbers_in_headings and self.region == "body" and self.stack:
            while self.stack and id(self.stack[-1]) in self.styles:
                self.stack.pop()
            if self.stack:
                self.notes_to(self.stack[-1], False)
                self.hold(self.stack[-1], index)
                return
        super().plain_heading(index, leaf)

    def provision(self, index: int, leaf: Leaf, unit: dict, heading: bool = False) -> None:
        roman = self.roman_section(leaf.text) if heading and self.region == "body" else None
        if roman:
            self.last_roman = ROMAN_NUMERALS.index(roman.group(1).casefold()) + 1
            node = self.open_provision(SECTION_DEPTH, f"{roman.group(1)}.", leaf, False)
            node.heading = leaf.text[roman.end() :].strip()
            self.notes_to(node, heading=False)
            self.hold(node, index)
            return
        label = self.label_of(leaf.text)
        item = (
            label is not None
            and self.region == "body"
            and unit.get("level") in (None, 0)
            and not self.lettered_restart()
            and bool(self.stack or not self.drafting.section.match(leaf.text))
            and (not self.drafting.section.match(leaf.text) or self.listed_here(index, leaf.text, heading))
        )
        if not item:
            super().provision(index, leaf, unit, heading)
            return
        node = self.open_listed(index, leaf, *label)
        if heading:
            node.heading = leaf.text[len(label[0]) :].strip()
        self.notes_to(node, heading=False)
        self.hold(node, index)

    def listed_here(self, index: int, text: str, heading: bool) -> bool:
        """Whether a line opening with "3." is an item of the open section, not section 3."""
        found = self.drafting.section.match(text)
        if found.group(2) or not found.group(1).isdigit():
            return False
        if self.roman_sections:
            return True
        number = int(found.group(1))
        items = [node for node in self.stack if self.styles.get(id(node)) == ("number", ".")]
        continues = bool(items) and number == int(number_of(items[-1].label)) + 1
        decimal = next((node for node in reversed(self.stack) if id(node) in self.decimals), None)
        if decimal is not None:
            # Under "1.7", the next decimal says whose number this is: "1.8" goes on within 1, "2.1" opens 2.
            top = int(number_of(decimal.label).split(".")[0])
            if number == top + 1 and not (number == 1):
                for later in self.leaves[index + 1 :]:
                    if later.role == "text" and (next_ := self.decimal(later.text)):
                        return int(next_.group(1).split(".")[0]) == top
                return continues and not heading
            return number == 1 or continues or (not heading and number <= top)
        last = self.last_section[0] if self.last_section else 0
        if heading:
            return False
        if self.numbers_in_headings:
            return number != last + 1 or continues or len(text) > 100 or self.item_after(index, number)
        if number == 1:
            before = next((leaf.text for leaf in reversed(self.leaves[:index]) if leaf.role == "text"), "")
            return bool(INTRODUCES_ITEMS.search(before))
        if not continues:
            return False
        if number != last + 1:
            return True
        before = next((leaf.text for leaf in reversed(self.leaves[:index]) if leaf.role == "text"), "")
        return bool(re.search(r"(?:[;,]|\band|\bor)\s*$", before))

    def item_after(self, index: int, number: int) -> bool:
        following = self.next_text(index)
        found = self.drafting.section.match(following.text) if following is not None else None
        return bool(found) and found.group(1) == str(number + 1) and not self.is_heading(following)

    def item_class(self, index: int, number: str, marks: str) -> str:
        """Whether an item's number is a number, a letter or a roman numeral: "i", "v" and "x" are what the open
        lists or, where those do not say, the next item make them."""
        if number.isdigit():
            return "number"
        if marks == "A.":
            return "capital"
        if number not in ROMAN_NUMERALS:
            return "letter"
        if number not in SINGLE_ROMANS:
            return "roman"
        last = {self.styles[id(n)]: number_of(n.label) for n in self.stack if id(n) in self.styles}
        letter, roman = last.get(("letter", marks)), last.get(("roman", marks))
        place = ROMAN_NUMERALS.index(number)
        as_letter = letter is not None and letter_after(letter) == number
        as_roman = roman == ROMAN_NUMERALS[place - 1] if place else True
        if as_letter != as_roman:
            return "letter" if as_letter else "roman"
        for later in self.leaves[index + 1 : index + 12]:
            label = self.label_of(later.text) if later.role == "text" else None
            if label and label[2] == marks and label[1] in (letter_after(number), ROMAN_NUMERALS[place + 1]):
                return "letter" if label[1] == letter_after(number) else "roman"
        return "roman"

    def open_listed(self, index: int, leaf: Leaf, label: str, number: str, marks: str) -> Node:
        """An item, beside the open one of its style; else inside the innermost open provision, where it begins its
        list, or the section, where its list's first items were lost."""
        for open_ in self.stack:  # "2. (1) …", whose "(2)" comes after its own items
            if open_.kind == "subsection" and re.fullmatch(r"\(\d{1,3}\)", open_.label):
                self.styles.setdefault(id(open_), ("number", "()"))
        style = (self.item_class(index, number, marks), marks)
        at = next((n for n, node in enumerate(self.stack) if self.styles.get(id(node)) == style), None)
        begins = number in ("1", "a", "i", "A")
        if at is not None and not (
            begins and number_of(self.stack[-1].label) != number and at < len(self.stack) - 1
        ):
            del self.stack[at:]
        elif at is not None:  # "(i) … (a) … (i)": the list begins again inside the innermost item
            pass
        elif not begins:
            over = ("capital",) if marks == "-" else ()  # its numbers run on through the capital letters
            while self.stack and self.styles.get(id(self.stack[-1]), over)[:1] != over:
                self.stack.pop()
        parent = self.stack[-1] if self.stack else self.container
        section = parent.kind in ("section", "document", "part", "chapter")
        kind = {
            "number": "subsection" if section else "subparagraph",
            "letter": "paragraph",
            "capital": "paragraph",
        }.get(style[0], "subparagraph")
        own = f"{BODY_TOKENS[kind]}_{slug(number)}"
        locator = own if parent is self.root else f"{parent.locator}__{own}"
        again = (id(parent), style[0])
        if begins and self.introduced_here(index):
            self.lists[again] = self.lists.get(again, 0) + 1
        if self.lists.get(again, 0) > 1:  # a provision's second list, numbered again: no misread number
            count = 2
            while locator in self.locators:
                locator = f"{parent.locator}__{own}_{count}"
                count += 1
        depth = min(max(parent.depth, 0) + 1, SUBPARAGRAPH_DEPTH)
        node = self.add(parent, kind, locator, leaf, label=label, depth=depth)
        self.stack.append(node)
        self.styles[id(node)] = style
        return node

    def introduced_here(self, index: int) -> bool:
        """Whether the line before opens a list: it ends with a colon or a dash, or is a heading."""
        before = next((leaf for leaf in reversed(self.leaves[:index]) if leaf.role == "text"), None)
        return before is not None and (self.is_heading(before) or bool(INTRODUCES_ITEMS.search(before.text)))

    def check_provisions(self) -> None:
        super().check_provisions()
        if any(node.kind == "section" for node in self.root.walk()):
            return
        lines = [
            leaf for leaf in self.leaves
            if leaf.role == "text" and (self.drafting.section.match(leaf.text) or self.decimal(leaf.text))
        ]  # fmt: skip
        if len(lines) >= 2:
            self.issue(
                "error",
                "provisions_missing",
                lines[0],
                f"No section was found, though {len(lines)} lines open with one's number (“{lines[0].text[:24]}…”): the "
                "contents may have no end, or a page's layout is misread",
            )

    @staticmethod
    def plain_locator(locator: str) -> str:
        """A locator with its number in figures: part_1 for part_I, part_ONE and part_1; sec_1 for sec_1.0."""
        token, _, number = locator.partition("_")
        if token == "sec":
            return locator.removesuffix(".0")
        words, number = GH_PART_NUMBERS.casefold().split("|"), number.casefold()
        values = ROMAN_NUMERALS if number in ROMAN_NUMERALS else words
        return (
            f"{token}_{values.index(number) + 1}"
            if token in ("part", "chap") and number in values
            else locator
        )

    def build(self) -> None:
        super().build()
        # Contents that list "1." where the text prints "1.0", or "PART I" where it prints "PART 1" or "PART ONE".
        resolved, known = set(), {self.plain_locator(locator): locator for locator in reversed(self.locators)}
        for node in self.root.walk():
            if node.kind == "contents_entry" and node.target not in self.locators:
                if target := known.get(self.plain_locator(node.target)):
                    node.target = target
                    resolved.add(node.leaves[0])
        at = {(self.leaves[i].page, self.leaves[i].unit) for i in resolved}
        self.issues = [
            i for i in self.issues if not (i.code == "contents_unmatched" and (i.page, i.unit) in at)
        ]


class ConstitutionBuilder(ActBuilder):
    """Uganda's Constitution: the Law Reform Commission's preface and summary of amendments (a notice), its table of
    contents and arrangements (the contents), the Preamble, the National Objectives (a part, whose objectives are
    numbered "I." to "XXIX."), then Articles in chapters numbered in words, and the schedules."""

    def __init__(self, serialized: Serialized, units: dict, drafting: Drafting):
        super().__init__(serialized, units, drafting)
        heads = [
            (i, leaf.text)
            for i, leaf in enumerate(self.leaves)
            if leaf.role == "text" and self.is_heading(leaf)
        ]

        def first(pattern: str, after: int = -1) -> int:
            return next((i for i, text in heads if i > after and re.match(pattern, text, re.I)), -1)

        self.preamble_at = first(r"(?:the\s+)?preamble\W*$")
        self.objectives_at = first(UG_OBJECTIVES.pattern, self.preamble_at)
        self.body_at = first(r"chapter\s+(?:one|1)\b", max(self.preamble_at, self.objectives_at))
        self.zones = {
            first(r"preface\W*$"): ("notice", "notice_preface"),
            first(r"table\s+of\s+contents|arrangement\s+of"): ("contents", "contents"),
            self.preamble_at: ("preamble", "preamble"),
        }

    def is_heading(self, leaf: Leaf) -> bool:
        return self.unit(leaf).get("kind") == "heading"

    def chapter_match(self, text: str) -> re.Match | None:
        return UG_CONSTITUTION_CHAPTER.match(text)

    def place(self, index: int, leaf: Leaf) -> None:
        if index >= self.body_at:
            if index == self.body_at:
                self.region, self.region_node, self.stack, self.container = "body", None, [], self.root
            named = self.schedule if self.awaiting_heading is self.schedule else None
            if (
                named is not None
                and leaf.role == "text"
                and self.drafting.schedule_reference.match(leaf.text)
            ):
                self.hold(
                    named, index
                )  # "Articles 5, 178." under "First Schedule.", whose heading comes next
                return
            super().place(index, leaf)
            return
        if leaf.role == "text" and index in self.zones:
            kind, locator = self.zones[index]
            self.open_region(kind, kind, locator, leaf).heading = leaf.text
        elif index == self.objectives_at:
            self.region, self.region_node = "objectives", None
            self.container = self.add(self.root, "part", "part_objectives", leaf)
            self.container.heading = leaf.text
        elif leaf.role != "text":
            self.table(index, leaf)
            return
        elif self.region == "objectives":
            self.objective(leaf)
        elif not self.root.heading and self.is_heading(leaf):
            self.root.heading = leaf.text
        owner = self.stack[-1] if self.stack else self.region_node or self.container
        self.notes_to(owner, False)
        self.hold(owner, index)

    def objective(self, leaf: Leaf) -> None:
        """Open the objective, or the item of one, that this line of the National Objectives begins."""
        numbered = UG_OBJECTIVE.match(leaf.text) if self.is_heading(leaf) else None
        item = re.match(r"^\((\w{1,5})\)(?=\s)", leaf.text)
        part = self.container
        if numbered:
            node = self.add(
                part,
                "paragraph",
                f"{part.locator}__para_{numbered.group(1)}",
                leaf,
                label=f"{numbered.group(1)}.",
            )
            node.heading, self.stack = numbered.group(2).strip(), [node]
        elif self.is_heading(leaf):
            self.stack = []
        elif item and self.stack:
            over = self.stack[0]
            locator = f"{over.locator}__subpara_{slug(item.group(1))}"
            self.stack = [over, self.add(over, "subparagraph", locator, leaf, label=item.group(0))]

    def build(self) -> None:
        super().build()
        # The Constitution's provisions are Articles, and its chapters are numbered in words: art_8a, chap_one.
        for node in self.root.walk():
            if node.kind == "section":
                node.kind = "article"
            node.locator = self.in_its_words(node.locator)
        self.locators = {node.locator: node for node in self.root.walk()}
        self.issues[:] = [replace(issue, message=self.in_its_words(issue.message)) for issue in self.issues]

    @staticmethod
    def in_its_words(text: str) -> str:
        text = re.sub(r"\bsec_(?=\d)", "art_", text)
        return re.sub(r"\bchap_[A-Z][A-Za-z]+", lambda found: found.group(0).lower(), text)


# What a sentence has and a title does not.
SENTENCE_VERBS = frozenset(
    "is are was were be been has have had shall may must will can does do applies apply means provided ends".split()
)
# "51. Cap. 377 LFN.", printed in the margin beside a section: a chapter or an Act cited, not a section.
MARGIN_CITATION = re.compile(r"^\W*\d+[A-Z]?\W+(?:Cap\b|Act\b|No\b|L\.?\s?[FZ]\.?\s?N)", re.IGNORECASE)


class NigerianConstitutionBuilder(ActBuilder):
    """Nigeria's Constitution, cited by its own sections (sec_33, chap_IV). It is the Schedule to the Act that
    promulgates it, whose sections 1 (1) and (2) are held in a notice so that sec_1 is the Constitution's. Its
    margin notes name schedules beside the sections that use them ("First Schedule." beside section 3), so a
    schedule opens only from the heading over them all, after the last section."""

    def __init__(self, serialized: Serialized, units: dict, drafting: Drafting):
        super().__init__(serialized, units, drafting)
        texts = [leaf.text if leaf.role == "text" else "" for leaf in self.leaves]

        def first(pattern: re.Pattern | str, after: int, heading: bool = False) -> int:
            return next(
                (
                    i
                    for i, text in enumerate(texts)
                    if i > after
                    and re.match(pattern, text)
                    and (not heading or self.unit(self.leaves[i]).get("kind") == "heading")
                ),
                len(texts),
            )

        self.preamble_at = first(re.compile(r"we,?\s+the\s+people\b", re.I), -1)
        self.body_at = first(CHAPTER, self.preamble_at)
        self.schedules_at = min(
            first(SCHEDULES, self.body_at, heading=True),
            first(re.compile(r"FIRST\s+SCHEDULE\b"), self.body_at, heading=True),
        )
        self.appended_at = first(NG_APPENDED, self.schedules_at)
        self.contents_at = min(first(CONTENTS, -1), self.preamble_at)
        self.promulgated_at = first(re.compile(r"an\s+act\s+to\s+promulgate\b", re.I), -1)

    def place(self, index: int, leaf: Leaf) -> None:
        if self.preamble_at == len(self.leaves):  # no Preamble: these are not its pages from the start
            super().place(index, leaf)
            return
        if index < self.body_at:
            self.before_body(index, leaf)
            return
        if index == self.body_at:
            self.region, self.region_node, self.stack, self.container = "body", None, [], self.root
        if index == self.appended_at:
            self.open_region("endmatter", "notice", f"notice_{self.next_number('notice')}", leaf)
            self.region_node.heading = leaf.text
            self.issue(
                "warning",
                "appended_instrument",
                leaf,
                "Another instrument is printed after the schedules. It is held as a notice, and its sections cannot "
                "be cited here: it needs a record of its own",
            )
        named = SCHEDULE.match(leaf.text) if leaf.role == "text" else None
        heading = self.unit(leaf).get("kind") == "heading"
        if named and (index < self.schedules_at or not heading):  # "Fourth Schedule." beside section 7
            owner = self.stack[-1] if self.stack else self.container
            self.notes_to(owner, False)
            self.hold(owner, index)
            return
        if self.region == "body" and self.out_of_run(index, leaf):  # "51. Cap. 377 LFN." beside section 315
            self.issue(
                "warning",
                "number_not_read",
                leaf,
                f"“{leaf.text[:24]}…” comes after section {self.last_section[0]} and the sections go on past it, so it "
                "is read as words, not a section: is it a margin note?",
            )
            owner = self.stack[-1] if self.stack else self.container
            self.notes_to(owner, False)
            self.hold(owner, index)
            return
        if self.region == "body" and leaf.role == "text" and self.titles_next(index, leaf):
            self.pending_notes.append(index)  # held by the section it is over, as a margin note is (F17)
            return
        if self.region == "body" and leaf.role == "text":
            self.title_run_on(index, leaf)
        super().place(index, leaf)

    def title_run_on(self, index: int, leaf: Leaf) -> None:
        """Say where the arrangement's title for the next section closes a paragraph of the one before it: the
        machine ran the two lines together, and only a person can part them on the page."""
        following = self.next_text(index)
        found = SECTION.match(following.text) if following is not None else None
        title = re.findall(r"\w+", self.arranged.get(self.number(found), "").casefold()) if found else []
        words = re.findall(r"\w+", leaf.text.casefold())
        if title and len(words) > len(title) and words[-len(title) :] == title:
            at = [m.start() for m in re.finditer(r"\w+", leaf.text)][-len(title)]
            # A sentence ended, and the title begins; or its stop was not read, and the title is long enough to
            # be no accident (V08).
            ended = leaf.text[:at].rstrip().endswith((".", ";", ":", "—", "?"))
            if ended or len(title) >= 3 and leaf.text[at].isupper():
                self.issue(
                    "warning",
                    "title_run_on",
                    leaf,
                    f"“{self.arranged[self.number(found)][:60]}” is the title of section {found.group(1)}, and is "
                    "at the end of the words before it: put it in a paragraph of its own",
                )

    def titles_next(self, index: int, leaf: Leaf) -> bool:
        """Whether a line is the title of the section after it ("Social Objectives." over section 17): the one the
        arrangement gives that section, or, where the arrangement's own line for it was not read, a short line
        that begins with a capital, ends the way titles do and is no sentence ("It is final.": KU-ST-01), which
        is said for a person to check."""
        following = self.next_text(index)
        found = SECTION.match(following.text) if following is not None else None
        if (
            not found
            or self.depth_of(leaf) is not None
            or CHAPTER.match(leaf.text)
            or NG_PART.match(leaf.text)
        ):
            return False
        number = self.number(found)
        if self.last_section and number <= self.last_section[0]:
            return False
        words = re.findall(r"\w+", leaf.text.casefold())
        if listed := self.arranged.get(number):
            return words == re.findall(r"\w+", listed.casefold())
        taken = (
            0 < len(words) <= 12
            and leaf.text[:1].isupper()
            and leaf.text.rstrip().endswith(".")
            and "—" not in leaf.text
            and SENTENCE_VERBS.isdisjoint(words)
        )
        if taken:
            self.issue(
                "warning",
                "title_assumed",
                leaf,
                f"“{leaf.text[:60]}” is taken for the title of section {found.group(1)}, which the arrangement does "
                "not list: if it closes the section before, put it in that section's paragraph",
            )
        return taken

    @cached_property
    def arranged(self) -> dict[int, str]:
        """What the arrangement of sections calls each section it lists."""
        lines = (SECTION.match(leaf.text) for leaf in self.leaves[self.contents_at : self.preamble_at])
        found: dict[int, str] = {}
        for line in filter(None, lines):
            found.setdefault(self.number(line), line.string[line.end(1) :].strip(" .—–-"))
        return found

    def out_of_run(self, index: int, leaf: Leaf) -> bool:
        """Whether a line's number is not above the last section's while the next section's is: the last number was
        right, and this is no section. Where the next one's is not above it either, the last was misread. So it was
        where this is the last one's number again and a number is missing just before or just after: one of the two
        was misread, and both are sections, said to be repeated and missing (F18)."""
        found = SECTION.match(leaf.text) if leaf.role == "text" else None
        if not found or not self.last_section or self.number(found) > self.last_section[0]:
            return False
        if self.number(found) == self.last_section[0] and found.group(1) != self.last_section[1].rstrip("."):
            return False  # "254A." after "254."
        later = (
            SECTION.match(line.text)
            for line in self.leaves[index + 1 : self.schedules_at]
            if line.role == "text"
        )
        following = next((self.number(match) for match in later if match), None)
        before = [
            self.number(m) for n in self.root.walk() if n.kind == "section" and (m := SECTION.match(n.label))
        ]
        # A number is missing just after, or just before, the last section: this line is that section, its own
        # number misread, whatever it was read as (V09). A citation in the margin is not ("51. Cap. 377 LFN.").
        skipped = (
            len(before) > 1 and before[-2] < self.last_section[0] - 1 and self.number(found) > before[-2]
        )
        if not MARGIN_CITATION.match(leaf.text) and (skipped or following == self.last_section[0] + 2):
            return False
        return following is None or following > self.last_section[0]

    @staticmethod
    def number(found: re.Match) -> int:
        return int(re.match(r"\d+", found.group(1)).group(0))

    def before_body(self, index: int, leaf: Leaf) -> None:
        """The cover and foreword, the promulgating Act, the arrangement and the Preamble, none with provisions."""
        if index == self.preamble_at:
            self.open_region("preamble", "preamble", "preamble", leaf)
        elif index == self.contents_at:
            self.open_region("contents", "contents", "contents", leaf).heading = leaf.text
        elif index == self.promulgated_at and index < self.contents_at:
            self.open_region("front", "notice", f"notice_{self.next_number('notice')}", leaf)
            self.region_node.heading = leaf.text
        elif leaf.role != "text":
            self.table(index, leaf)
            return
        elif self.region == "contents":
            self.contents_entry(index, leaf, self.unit(leaf))
            return
        elif not self.root.heading and self.unit(leaf).get("kind") == "heading":
            self.root.heading = leaf.text
        owner = self.region_node or self.root
        self.notes_to(owner, False)
        self.hold(owner, index)


class AmendingClauses:
    """How South Africa's amending laws quote: "… is hereby amended by the following-" then "(a) by the substitution
    …" introduces clauses, not a quotation, and the margin heading over the next clause ends one whose closing mark
    was lost."""

    def quoting(self, index: int, leaf: Leaf) -> bool:
        text = leaf.text
        if self.quotation is None and self.introduced is not None and ZA_CLAUSE.match(text):
            self.introduced = None  # "… is hereby amended by the following-" then "(a) by the substitution …"
        elif self.quotation is not None and self.is_heading(leaf) and ZA_AMENDING_HEADING.match(text):
            following = self.next_text(index)
            found = self.drafting.section.match(following.text) if following is not None else None
            if found and self.last_section and found.group(1) == str(self.last_section[0] + 1):
                self.quotation = None
                return False
        return super().quoting(index, leaf)


class ActOfParliamentBuilder(AmendingClauses, ActBuilder):
    """A South African Act (za-act-1). Its contents go by several names ("CONTENT OF ACT", "INDEX") and come before or
    after the enacting words; they end where the Act prints again the first chapter, part or section they list, or at
    the heading over it. An amending Act quotes the sections it changes: they are that section's words."""

    def __init__(self, serialized: Serialized, units: dict, drafting: Drafting):
        super().__init__(serialized, units, drafting)
        self.body_at = self.body_after_contents()
        self.before_body = False  # the line is before the body found after the contents

    def is_heading(self, leaf: Leaf) -> bool:
        return self.unit(leaf).get("kind") == "heading"

    def quoting(self, index: int, leaf: Leaf) -> bool:
        """The Act's own next clause or section ends a quotation whose closing mark was lost: "(b) by the substitution
        for … of the following paragraph:", "6. Section 4 of the principal Act is hereby amended …"."""
        text = leaf.text
        if self.quotation is not None and not text.startswith(OPENING_MARKS):
            clause = ZA_CLAUSE.match(text) and (
                self.drafting.amends.search(text) or ZA_LETTERED_CLAUSE.match(text)
            )
            section = ZA_AMENDING_SECTION.match(text)
            last = self.last_section[0] if self.last_section else 0
            if clause or (section and last < int(section.group(1)) <= last + 4):
                self.quotation = None
                return False
        return super().quoting(index, leaf)

    def body_after_contents(self) -> int:
        """The line the body opens with after the contents: section 1, or the first chapter or part they list, printed
        with the section's words after it, or the heading over it; else -1. The contents list a schedule's own "1."
        too, with its "2." straight after it."""
        opened, listed, titles = -1, [], set()
        for index, leaf in enumerate(self.leaves):
            if leaf.role != "text":
                continue
            if opened < 0:
                if self.drafting.contents.match(leaf.text):
                    opened = index
                elif self.drafting.section.match(leaf.text):
                    return -1
                continue
            entry = self.entry_of(leaf.text)
            if entry is None and clean(leaf.text).casefold() in titles and self.is_heading(leaf):
                return index  # "Definitions" over a section 1 that lost its number
            if entry is None or entry[2] == "schedule":
                continue
            if entry[1] == "sec_1" and not titles and len(leaf.text) < 100:
                titles.add(clean(self.drafting.section.sub("", leaf.text)).casefold())
            if entry[2] != "section":
                parted = entry[2] == "part" and any(name.startswith("chap") for name in listed)
                if entry[1] in listed[:2] and not parted:  # every chapter listed may have its own "Part 1"
                    return index
            elif entry[1] == "sec_1" or entry[1] in listed[:3]:
                if self.says_words(index):
                    return self.headed_from(index, opened)
            listed.append(entry[1])
        return -1

    def says_words(self, index: int) -> bool:
        """Whether a numbered line is a section's words rather than an entry of the contents, which is short and has
        the next entry after it."""
        text, following = self.leaves[index].text, self.next_text(index)
        if len(text) > 150:
            return True
        if following is None or self.entry_of(following.text):
            return bool(re.search(r"[.:;—–]\W*$", text)) and len(text) > 60
        words = not self.is_heading(following) and len(following.text) > 60  # under "1. Purpose of this Act"
        return words or not following.text[:1].isalnum() or bool(re.search(r"[.:;,—–-]\W*$", text))

    def headed_from(self, index: int, after: int) -> int:
        """The first chapter or part printed over this line, with the headings between; else the heading over it
        ("Definitions" over "1. In this Act …"), or the line itself."""
        start = index
        for at in range(index - 1, max(after, index - 8), -1):
            leaf = self.leaves[at]
            if (
                leaf.role != "text"
                or self.drafting.contents.match(leaf.text)
                or self.drafting.preamble.match(leaf.text)
            ):
                break
            entry = self.entry_of(leaf.text)
            if entry is None and self.is_heading(leaf):
                start = at if start == index and at == index - 1 else start
            elif entry and re.search(r"(?:chap|part)_(?:1|I|A)$", entry[1]):
                start = at
            else:
                break
        return start

    def plain_heading(self, index: int, leaf: Leaf) -> None:
        """The next section's number and heading on a line of their own open the section: "1. Purpose of this Act",
        then its words, as a consolidated Act prints them. Where the words repeat the number, they open it."""
        found = self.drafting.section.match(leaf.text) if self.region == "body" else None
        if found:
            number, last = int(re.match(r"\d+", found.group(1)).group(0)), self.last_section
            following = self.next_text(index)
            again = following is not None and (same := self.drafting.section.match(following.text))
            repeated = bool(again) and same.group(1) == found.group(1)
            if not repeated and (0 <= number - last[0] <= AHEAD if last else number == 1):
                self.provision(index, leaf, self.unit(leaf), heading=True)
                return
        super().plain_heading(index, leaf)

    def preamble_begins(self, index: int) -> bool:
        """The heading "PREAMBLE" over its words, never the entry for a schedule's own."""
        following = self.next_text(index)
        own = following is not None and self.entry_of(following.text) is None
        return own and bool(ZA_PREAMBLE_HEADING.match(self.leaves[index].text))

    def body_starts(self, text: str, heading_unit: bool) -> bool:
        return not self.before_body and super().body_starts(text, heading_unit)

    def contents_ends(self, leaf: Leaf, unit: dict) -> bool:
        return self.body_at < 0 and super().contents_ends(leaf, unit)

    def place(self, index: int, leaf: Leaf) -> None:
        if index == self.body_at and self.region in ("front", "contents", "preamble"):
            self.region, self.region_node = "body", None
        self.before_body = index < self.body_at
        if self.region == "contents" and leaf.role == "text" and self.preamble_begins(index):
            if "preamble" in self.locators:  # after the long title and the contents: the document's own words
                self.region, self.region_node = "front", None
                self.notes_to(self.root, False)
                self.hold(self.root, index)
            else:
                node = self.open_region("preamble", "preamble", "preamble", leaf)
                self.notes_to(node, False)
                self.hold(node, index)
            return
        super().place(index, leaf)


class NoticeBuilder(AmendingClauses, GuidanceBuilder):
    """South Africa's Government, General and Board Notices. The Schedule that holds the regulations is the body: what
    the notice says over it, numbered or not, is front matter; a schedule after the regulations is a schedule. An
    amending notice quotes the regulations it changes. A notice that numbers nothing is one document."""

    def __init__(self, serialized: Serialized, units: dict, drafting: Drafting):
        super().__init__(serialized, units, drafting)
        self.body_at = self.body_schedule()
        listed = [at for at in (self.contents_start, self.unheaded) if at >= 0]
        if (
            listed and min(listed) < self.body_at
        ):  # the Schedule's name among the regulations its contents list
            self.body_at = -1
        self.bare_at = self.bare_body()
        if self.contents_start >= 0 and self.unheaded_end < 0:
            self.unheaded_end = self.contents_repeat()
        self.numbers_in_headings = self.roman_sections or self.headings_number()

    def headings_number(self) -> bool:
        """Whether the regulations' numbers are in their headings ("2. Objective") rather than under them ("Objective",
        then "2. The objective …"): the forms in the schedules, numbered their own way, say nothing of it."""
        inside = under = 0
        before = None
        for leaf in self.leaves[max(self.body_at, self.unheaded_end, self.contents_start, 0) + 1 :]:
            if leaf.role != "text":
                continue
            heading = self.is_heading(leaf)
            if heading and inside + under and self.drafting.schedule.match(leaf.text):
                break
            if self.drafting.section.match(leaf.text) or self.decimal(leaf.text):
                inside += heading
                under += (
                    not heading
                    and before is not None
                    and self.is_heading(before)
                    and not self.opening_number(before)
                )
            before = leaf
        return inside >= 3 and inside >= under

    def body_schedule(self) -> int:
        """The line "SCHEDULE" (or "ANNEXURE A") that the body follows: its first number is 1, and the notice over it
        numbers at most a few paragraphs of its own, under no heading; else -1. "Schedule 1" after numbered
        paragraphs is a schedule to them."""
        numbered, words, before = 0, 0, None
        for index, leaf in enumerate(self.leaves):
            if leaf.role != "text":
                continue
            found = self.drafting.schedule.match(leaf.text)
            if found and len(leaf.text) < 40 and self.is_heading(leaf):
                if numbered and any(found.groups()):
                    return -1
                opens = next(
                    (n for later in self.leaves[index + 1 : index + 40] if (n := self.opening_number(later))),
                    None,
                )
                return index if opens == "1" else -1
            if self.opening_number(leaf):
                numbered += 1
                titled = before is not None and self.is_heading(before) and not before.text.isupper()
                if titled and not self.opening_number(before):
                    return -1  # "Definitions" over "1. In these Regulations …": the regulations themselves
            words += len(leaf.text.split())
            if numbered > 8 or words > 1500:
                return -1
            before = leaf
        return -1

    def numbered_heading(self, text: str) -> bool:
        """The heading "4 Parties to an appeal" too, where 4 is the section expected next."""
        return super().numbered_heading(text) or self.bare_section(text) is not None

    def contents_repeat(self) -> int:
        """Where the body prints again the first chapter, part or regulation its contents list, with no line as long
        as a provision's words between them; else -1."""
        listed: list[str] = []
        repeated = 0
        for index in range(self.contents_start + 1, len(self.leaves)):
            leaf = self.leaves[index]
            if leaf.role != "text":
                continue
            if len(leaf.text) > 4 * WORDS and not DOTS.search(leaf.text):
                return -1
            entry = self.entry_of(leaf.text)
            if entry is None or entry[2] not in ("chapter", "part", "section"):
                continue
            target = entry[1].casefold()
            if listed and target == listed[0] and len(listed) >= 3:
                return index
            repeated += target in listed
            if repeated > 2:  # the body has begun: it lost the first entry's number
                return -1
            listed.append(target)
        return -1

    def heads_first(self, index: int, leaf: Leaf) -> bool:
        """Whether this is the first regulation's heading: "Definitions" over "1. In these Regulations …"; a title over
        it is in capitals."""
        if (
            leaf.role != "text"
            or not self.is_heading(leaf)
            or self.opening_number(leaf)
            or index < self.contents_start
        ):
            return False
        letters = [c for c in leaf.text if c.isalpha()]
        if 2 * sum(c.isupper() for c in letters) > len(letters) and len(letters) > 20:
            return False
        if self.drafting.contents.match(leaf.text) or self.drafting.preamble.match(leaf.text):
            return False
        following = self.next_text(index)
        return following is not None and not self.is_heading(following) and (
            (found := self.drafting.section.match(following.text)) is not None and found.group(1) == "1"
        )  # fmt: skip

    def bare_body(self) -> int:
        """The heading "1 Definitions" that opens a body whose numbers are printed without full stops, with "2 …" after
        it and no section numbered the usual way before it; else -1."""
        opened = -1
        for index, leaf in enumerate(self.leaves):
            if leaf.role != "text":
                continue
            found = BARE_SECTION.match(leaf.text)
            if (
                found
                and len(leaf.text) < 200
                and (found.group(1) == "2" if opened >= 0 else found.group(1) == "1")
            ):
                if opened >= 0:
                    return opened
                opened = index
            elif self.drafting.section.match(leaf.text) or self.decimal(leaf.text):
                return -1
        return -1

    def opening_number(self, leaf: Leaf) -> str | None:
        """The section a line opens, as "1" for "1.", "1.1" and "PART 1" with "CHAPTER I" alike."""
        if leaf.role != "text":
            return None
        if self.drafting.part.match(leaf.text) or self.chapter_match(leaf.text):
            return "1"
        found = self.drafting.section.match(leaf.text) or self.decimal(leaf.text)
        return found.group(1).split(".")[0] if found else None

    def place(self, index: int, leaf: Leaf) -> None:
        if index <= self.body_at:
            if leaf.role != "text":
                self.table(index, leaf)
                return
            if not self.root.heading and self.is_heading(leaf):
                self.root.heading = leaf.text
            if index < self.body_at and self.region == "front" and self.drafting.preamble.match(leaf.text):
                self.open_region("preamble", "preamble", "preamble", leaf)
            owner = self.root if index == self.body_at else self.region_node or self.root
            if index == self.body_at:
                self.region, self.region_node = "front", None
            self.notes_to(owner, False)
            self.hold(owner, index)
            return
        if self.region in ("front", "preamble") and self.heads_first(index, leaf):
            self.region, self.region_node = "body", None
        if index == self.bare_at and self.region != "body":
            self.contents_start = self.unheaded = self.unheaded_end = -1
            self.region, self.region_node = "body", None
        recital = (
            leaf.role == "text"
            and self.region in ("front", "contents")
            and self.drafting.preamble.match(leaf.text)
        )
        if recital and "preamble" in self.locators:  # "PREAMBLE" and its recitals, after the Minister's words
            self.region, self.region_node = "front", None
            self.notes_to(self.root, False)
            self.hold(self.root, index)
            return
        super().place(index, leaf)


# --- rw-law-1 ----------------------------------------------------------------------------------------


class RwandaBuilder(Builder):
    """One language column of a Rwandan law. Article and division headings are recognised in
    heading units only, as in the side-by-side view, so the contents list is not mistaken for the
    body. Text within an article is held by the article."""

    DIVISION_KINDS = {"title": "title", "chapter": "chapter", "section": "division", "subsection": "division"}
    DIVISION_TOKENS = {"title": "title", "chapter": "chap", "section": "dvs", "subsection": "subdvs"}
    RANK = {"title": 0, "chapter": 1, "section": 2, "subsection": 3}
    CONTENTS = re.compile(r"^(?:ishakiro|table\s+of\s+contents|table\s+des\s+mati[eè]res)\b", re.I)
    SIGNATURE = re.compile(r"^(?:bikorewe\s+i|done\s+at|fait\s+[àa])\b", re.I)

    def __init__(self, language: str, *args):
        super().__init__(*args)
        from ingestion import rw_gazette

        self.language, self.rw = language, rw_gazette
        self.article_pattern = rw_gazette.ARTICLE.get(language)
        self.divisions = rw_gazette.DIVISIONS.get(language, [])
        self.open: list[tuple[int, Node]] = []  # open divisions with their rank
        self.article: Node | None = None
        self.region_node: Node | None = None
        self.counts: dict[str, int] = {}
        self.base: Node = self.root  # what articles open in: the law, or an agreement annexed to it
        # Where each article and division heading is printed, to tell the contents from the body.
        self.printed: dict[str, list[int]] = {}
        for index, leaf in enumerate(self.leaves):
            key = self.heading_key(clean(leaf.text)) if self.unit(leaf).get("kind") == "heading" else None
            if leaf.role == "text" and key:
                self.printed.setdefault(key, []).append(index)

    def heading_key(self, text: str) -> str | None:
        """What a heading names, as the contents and the body both print it: an article or a division."""
        for name, pattern in self.divisions:
            if found := pattern.match(text):
                return f"{name}:{slug(found.group(1))}"
        found = self.article_pattern.match(text) if self.article_pattern else None
        return f"art:{self.rw._number(found.group(1))}" if found else None

    def printed_again(self, index: int, key: str | None) -> bool:
        return bool(key) and any(later > index for later in self.printed.get(key, ()))

    def listed(self, index: int, text: str) -> bool:
        """Whether a heading inside the contents is one of their lines, set as a heading by the reviewer: the
        body prints it again, and no words of its own follow it before the next heading (rw-law-037-2026,
        whose three contents lines were read as its articles, and its articles as art_1_2 …)."""
        if not self.printed_again(index, self.heading_key(text)):
            return False
        for leaf in self.leaves[index + 1 :]:
            if leaf.role == "text":
                return self.unit(leaf).get("kind") == "heading" or bool(
                    self.LAW_TITLE.match(clean(leaf.text))
                )
        return True

    # The law's title printed again over its body, after the contents: "LAW Nº 037/2026 OF …", "ITEGEKO Nº …".
    LAW_TITLE = re.compile(r"^(?:(?:ORGANIC\s+)?LAW|ITEGEKO(?:\s+NGENGA)?|LOI(?:\s+ORGANIQUE)?)\s+N\s*[°ºo]")

    def owner(self) -> Node:
        return self.article or (self.open[-1][1] if self.open else self.region_node or self.root)

    def place(self, index: int, leaf: Leaf) -> None:
        unit, text = self.unit(leaf), clean(leaf.text)
        heading_unit = unit.get("kind") == "heading"
        if self.CONTENTS.match(text):
            self.region_node, self.article, self.open = (
                self.add(self.root, "contents", "contents", leaf),
                None,
                [],
            )
            self.region_node.heading = text
            self.notes_to(self.region_node, False)
            self.hold(self.region_node, index)
            return
        if self.SIGNATURE.match(text):
            self.counts["notice"] = self.counts.get("notice", 0) + 1
            self.region_node = self.add(self.root, "notice", f"notice_{self.counts['notice']}", leaf)
            self.article, self.open = None, []
            self.notes_to(self.region_node, False)
            self.hold(self.region_node, index)
            return
        if type(self) is RwandaBuilder and self.annexed(index, text, heading_unit):
            self.open_annexed(index, leaf, text)
            return
        if heading_unit:
            contents = self.region_node is not None and self.region_node.kind == "contents"
            if contents and type(self) is RwandaBuilder and self.listed(index, text):
                self.notes_to(self.region_node, False)
                self.hold(self.region_node, index)
                return
            for name, pattern in self.divisions:
                found = pattern.match(text)
                if found:
                    self.division(index, leaf, name, found)
                    return
            found = self.article_pattern.match(text) if self.article_pattern else None
            if found:
                self.open_law_article(index, leaf, text, found)
                return
        elif (
            type(self) is RwandaBuilder
            and not (self.region_node is not None and self.region_node.kind == "contents")
            and (found := self.bare_article(text))
        ):  # never a contents line printed over two ("Article 9:", then its title)
            self.open_law_article(index, leaf, text, found)
            return
        owner = self.owner()
        self.notes_to(owner, False)
        self.hold(owner, index)

    def bare_article(self, text: str) -> re.Match | None:
        """An article's number alone on a line that is not a heading unit ("ART. 2.", as Organic Law 1/1985 prints
        each article over its words, which its reading left as paragraphs): never a reference, which goes on."""
        found = self.article_pattern.match(text) if self.article_pattern else None
        return found if found and not (found.group(2) or found.group(3)) and len(text) <= 20 else None

    def open_law_article(self, index: int, leaf: Leaf, text: str, found: re.Match) -> None:
        """An article, its locator within the agreement annexed to the law where it is in one."""
        if self.region_node is not None and self.region_node.kind == "contents":
            self.region_node = None  # the first article heading ends the contents list
        number = self.rw._number(found.group(1))
        parent = self.open[-1][1] if self.open else self.root
        own = f"art_{slug(str(number))}"
        self.article = self.add(
            parent,
            "article",
            own if self.base is self.root else f"{self.base.locator}__{own}",
            leaf,
            label=text[: found.end(1)],
        )
        self.article.heading = (found.group(2) or found.group(3) or "").strip()
        self.notes_to(self.article, True)
        self.hold(self.article, index)

    # An agreement a ratification law prints after its own articles ("LOAN AGREEMENT", "ANNEX"), in capitals as
    # a heading: an annex, whose articles restart and are qualified by it (annex_1__art_1), never the law's own
    # articles again (rw-law-076-2024's loan agreement, published as art_1_2 …).
    ANNEXED = re.compile(
        r"^(?:(?:ANNEX(?:URE|E)?|UMUGEREKA)\b.*|(?:[A-Z][A-Z ,.'’()&-]{0,80}\s)?(?:AGREEMENT|CONVENTION|PROTOCOL|ACCORD)S?)$",
        re.S,
    )

    def annexed(self, index: int, text: str, heading_unit: bool) -> bool:
        """Whether a line after the law's own articles opens an agreement annexed to it (ANNEXED): a heading, or a
        line in capitals where the next article heading numbers its articles from 1 again."""
        if len(text) > 120 or not self.ANNEXED.match(text) or self.base is not self.root:
            return False
        if not any(node.kind == "article" for node in self.locators.values()):
            return False
        return heading_unit or self.restarts_after(index)

    def restarts_after(self, index: int) -> bool:
        for leaf in self.leaves[index + 1 :]:
            text = clean(leaf.text)
            found = self.article_pattern.match(text) if self.article_pattern else None
            if leaf.role == "text" and found and self.unit(leaf).get("kind") == "heading":
                return str(self.rw._number(found.group(1))) == "1"
        return False

    def open_annexed(self, index: int, leaf: Leaf, text: str) -> None:
        self.counts["annex"] = self.counts.get("annex", 0) + 1
        node = self.add(self.root, "annex", f"annex_{self.counts['annex']}", leaf, heading=text)
        self.region_node, self.article, self.base = node, None, node
        self.open = [(-1, node)]  # below every division: what opens in the annex is within it
        self.notes_to(node, False)
        self.hold(node, index)

    def division(self, index: int, leaf: Leaf, name: str, found: re.Match) -> None:
        rank = self.RANK[name]
        while self.open and self.open[-1][0] >= rank:
            self.open.pop()
        parent = self.open[-1][1] if self.open else self.root
        token = f"{self.DIVISION_TOKENS[name]}_{slug(found.group(1))}"
        locator = token if parent is self.root else f"{parent.locator}__{token}"
        node = self.add(parent, self.DIVISION_KINDS[name], locator, leaf, label=leaf.text[: found.end(1)])
        node.heading = (found.group(2) or "").strip()
        self.open.append((rank, node))
        self.article, self.region_node = None, None
        self.notes_to(node, False)
        self.hold(node, index)


class TreatyBuilder(RwandaBuilder):
    """One language column of a treaty, convention, protocol, charter or agreement as Rwanda keeps it (the
    Law Reform Commission's files of its international instruments, rw-treaty-1): rw-law-1's divisions and
    articles in each language, with what a treaty prints and a law does not. Its title is the first
    heading; the notes after it (translated from, adopted at, ratified by) are front matter. The preamble
    opens at its name ("PREAMBLE", "PRÉAMBULE", "IRANGASHINGIRO") and holds the recitals and the agreeing
    words to the first division or article. The contents ("ARRANGEMENT OF ARTICLES", "TABLE DES MATIÈRES",
    "ISHAKIRO", or those words ending the title's heading) hold every heading the body prints again, so
    they end at the first one printed only once. An article's heading is the line after its number where
    the number has none: a heading, or a short line in capitals ("DEFINITIONS"). "IN WITNESS WHEREOF" and
    "EN FOI DE QUOI" open the signatures' notice, as "Done at", "Fait à" and "Bikorewe" do; an annex
    named after them ("ANNEX I", "ANNEXE", "UMUGEREKA") is an annex of the document, whose divisions and
    articles restart and are qualified by it (annex_i__art_1)."""

    CONTENTS = re.compile(
        r"^(?:ishakiro|(?:table\s+of\s+)?contents|arrangement\s+of\s+articles|table\s+des\s+mati[eè]res|sommaire)"
        r"\s*[.:*]*$",  # "TABLE OF CONTENTS *", its note on what an editor added
        re.I,
    )
    CONTENTS_AFTER_TITLE = re.compile(r"\barrangement\s+of\s+articles\s*$", re.I)
    PREAMBLE = re.compile(r"^(?:preamble|pr[ée]ambule|irangashingiro|iriburiro)\s*[.:]?$", re.I)
    SIGNATURE = re.compile(
        r"^(?:in\s+witness\s+whereof|en\s+foi\s+de\s+quoi|bikorewe\b|done\s+(?:at|in)\b|fait\s+[àa]\b)", re.I
    )
    ANNEX = re.compile(
        r"^(?:annex(?:ure|e)?|umugereka)(?!\w)(?:\s+(?:n[°o]\s*)?([ivxlc]{1,6}|\d{1,2}|[a-z])(?!\w))?"
        r"\s*[.:—–-]?\s*(.*)$",  # never "Annexes shall …"
        re.I | re.S,
    )
    # A line in capitals, the article's heading where it is not set as one: "DEFINITIONS".
    HEADING_LINE = re.compile(r"^(?=(?:[^A-ZÀ-Ý]*[A-ZÀ-Ý]){3})[^a-zà-ÿ]{3,120}(?<![;,])$")

    def __init__(self, language: str, *args):
        super().__init__(language, *args)
        self.heading_due: Node | None = None  # an article printed without its heading, which may follow
        self.base: Node = self.root  # what articles open in: the document, or an annex
        self.signed = False  # the signatures are printed: what is named an annex after them is one
        # Where each heading is printed, and the preamble's name, to tell the contents from the body.
        self.printed: dict[str, list[int]] = {}
        for index, leaf in enumerate(self.leaves):
            text = clean(leaf.text)
            key = self.preamble_key(text) or (
                self.heading_key(text) if self.unit(leaf).get("kind") == "heading" else None
            )
            if leaf.role == "text" and key:
                self.printed.setdefault(key, []).append(index)

    def preamble_key(self, text: str) -> str | None:
        return "preamble" if self.PREAMBLE.match(text) else None

    def heading_key(self, text: str) -> str | None:
        """What a heading names, as the contents and the body both print it: an article or a division."""
        for name, pattern in self.divisions:
            if found := pattern.match(text):
                return f"{name}:{slug(found.group(1))}"
        found = self.article_pattern.match(text) if self.article_pattern else None
        return f"art:{self.rw._number(found.group(1))}" if found else None

    def printed_again(self, index: int, key: str | None) -> bool:
        return bool(key) and any(later > index for later in self.printed.get(key, ()))

    def put(self, node: Node, index: int) -> None:
        self.notes_to(node, False)
        self.hold(node, index)

    def place(self, index: int, leaf: Leaf) -> None:
        unit, text = self.unit(leaf), clean(leaf.text)
        heading_unit = unit.get("kind") == "heading"
        due, self.heading_due = self.heading_due, None
        contents = self.region_node is not None and self.region_node.kind == "contents"
        if not self.root.heading and heading_unit and not (self.root.children or self.open or self.article):
            self.root.heading = text  # the title, the contents' name perhaps after it
            self.put(self.root, index)
            if self.CONTENTS_AFTER_TITLE.search(text):
                self.region_node = self.add(self.root, "contents", "contents", leaf, heading=text)
            return
        if self.preamble_key(text) and not (contents and self.printed_again(index, "preamble")):
            self.region_node, self.article, self.open = (
                self.add(self.root, "preamble", "preamble", leaf),
                None,
                [],
            )
            self.put(self.region_node, index)
            return
        if contents and heading_unit and self.printed_again(index, self.heading_key(text)):
            self.put(self.region_node, index)  # a heading the contents list
            return
        signing = self.region_node is not None and self.region_node.kind == "notice" and not self.article
        self.signed = self.signed or signing
        if signing and self.SIGNATURE.match(text):
            self.put(self.region_node, index)  # "IN WITNESS WHEREOF …" then "Done at …": one notice
            return
        found = self.ANNEX.match(text) if self.signed else None
        if found and (heading_unit or (found.group(1) and len(text) <= 200)):  # "Annex V: Information …"
            self.open_annex(index, leaf, found)
            return
        article = self.article_pattern.match(text) if self.article_pattern and heading_unit else None
        if article and not any(pattern.match(text) for _, pattern in self.divisions):
            self.open_article(index, leaf, article)
            return
        if due is not None and (heading_unit or self.HEADING_LINE.match(text)):
            due.heading = text  # "ARTICLE 1" then "DEFINITIONS"; "Annex III:" then its title
            self.put(due, index)
            return
        super().place(index, leaf)

    def repeatable(self) -> set[int]:
        """An annex's articles and divisions repeat the body's headings ("ARTICLE 1"): not running heads."""
        kinds = ("article", "title", "chapter", "division", "annex")
        return super().repeatable() | {n.leaves[0] for n in self.root.walk() if n.kind in kinds and n.leaves}

    def open_article(self, index: int, leaf: Leaf, found: re.Match) -> None:
        """An article, as rw-law-1 opens one, its locator within the annex it is in."""
        if self.region_node is not None and self.region_node.kind == "contents":
            self.region_node = None  # the first article heading not printed again ends the contents
        number = self.rw._number(found.group(1))
        parent = self.open[-1][1] if self.open else self.root
        own = f"art_{slug(str(number))}"
        locator = own if self.base is self.root else f"{self.base.locator}__{own}"
        self.article = self.add(parent, "article", locator, leaf, label=clean(leaf.text)[: found.end(1)])
        self.article.heading = (found.group(2) or found.group(3) or "").strip()
        self.notes_to(self.article, True)
        self.hold(self.article, index)
        self.heading_due = None if self.article.heading else self.article

    def open_annex(self, index: int, leaf: Leaf, found: re.Match) -> None:
        number = found.group(1) or str(1 + sum(1 for c in self.root.children if c.kind == "annex"))
        printed = clean(leaf.text)
        label = printed[: len(printed) - len(found.group(2))].strip(" :.-–—")
        node = self.add(
            self.root, "annex", f"annex_{slug(number)}", leaf, label=label, heading=found.group(2).strip()
        )
        self.region_node, self.article, self.base = node, None, node
        self.open = [(-1, node)]  # below every division: what opens in the annex is within it
        self.put(node, index)
        self.heading_due = None if node.heading else node


# --- ohada-uniform-act-1 -----------------------------------------------------------------------------

# A division of a Uniform Act as the Journal officiel prints it (AUSCGIE, 2014): its name and number, then
# its title on the same line or on the next heading: "TITRE 1 - DEFINITION DE LA SOCIETE", "LIVRE 1" then
# "CONSTITUTION DE LA SOCIETE COMMERCIALE", "LIVRE 10 - (NOUVEAU) - CAPITAL VARIABLE", "Chapitre 1 -FORME
# DES STATUTS" (the SOMMAIRE's case, which also prints "Chapitre1- ETATS FINANCIERS"); divisions inserted
# by a revision number as articles do ("CHAPITRE 2-1 ATTRIBUTION GRATUITE D'ACTIONS", "LIVRE 4-2"). Each
# name's rank, node kind and locator token.
OHADA_DIVISIONS = {
    "PARTIE": (0, "part", "part"),
    "LIVRE": (1, "division", "book"),
    "TITRE": (2, "title", "title"),
    "SOUS-TITRE": (3, "division", "subtitle"),
    "CHAPITRE": (4, "chapter", "chap"),
    "SECTION": (5, "division", "dvs"),
}
OHADA_DIVISION = re.compile(
    r"^(PARTIE|LIVRE|TITRE|SOUS-TITRE|CHAPITRE|Chapitre|SECTION|Section)(?:\s+|(?=\d))"
    r"(\d{1,3}(?:-\d{1,2})?|PR[ÉE]LIMINAIRE|[IVXL]{1,6})"
    r"(?!\w)\s*[-–—:.]?\s*(.*)$",
    re.S,
)
# "Article 4", "Article 2-1" (inserted after article 2), "Article 626-1-1-1" (after 626-1-1), "Article
# premier", "Article 1er". In a heading, the words after it ("Article 5 : Champ d'application") are the
# article's heading; in a paragraph they are its first alinéa ("Article 198 : A peine de nullité, les
# sociétés …", as articles the 2014 revision rewrote are printed).
OHADA_ARTICLE = re.compile(
    r"^(?:Article|ARTICLE|Art\.)\s+(premier|1er|\d{1,4}(?:-\d{1,3}){0,4})(?![\w-])\s*(?:[:.—–-]\s*(.*))?$",
    re.S,
)
OHADA_ITEM = re.compile(r"^(\d{1,2}\s?°\)?|[a-z]\))(?=\s)")  # "1°)", "2°", "a)": an item's printed number


def folded(text: str) -> str:
    """Letters and digits only, without accents or case: a title as the SOMMAIRE and the body both
    print it."""
    plain = unicodedata.normalize("NFD", text)
    return "".join(c for c in plain if c.isalnum() and not unicodedata.combining(c)).casefold()


class UniformActBuilder(Builder):
    """An OHADA Uniform Act in French. Before the body: the issue's cover and its SOMMAIRE, whose
    division lines are contents entries pointing to the divisions they list; the Act's title ("ACTE
    UNIFORME RELATIF …"); the Council of Ministers' preamble ("Le Conseil des Ministres …", "Vu …"), to
    the words "… dont la teneur suit". Divisions nest by rank (PARTIE, LIVRE, TITRE, SOUS-TITRE,
    CHAPITRE, Section) and are qualified by the divisions they are in, because each restarts its
    numbering (part_1__book_1__title_3__chap_2); articles are numbered through the Act (art_12, and
    art_2-1 inserted after it). Each unit of an article after its heading is an alinéa, numbered in
    order (art_10__al_2): a list's items too, as French drafting counts alinéas, with their printed
    number as label ("1°)"). A heading printed without its number that the SOMMAIRE lists, under
    the division it is in, is that division (the Journal officiel numbers a chapter's first section
    only: "Section 1 - Principe", then "Nature" for Section 2): its locator is the SOMMAIRE's, its
    label empty, and a warning says so. Any other heading groups the articles after it. "Fait à …"
    opens the signatures' notice."""

    CONTENTS = re.compile(r"^(?:sommaire|table\s+des\s+mati[eè]res)\b", re.I)
    TITLE = re.compile(r"^acte\s+uniforme\b", re.I)
    PREAMBLE = re.compile(r"^(?:le\s+conseil\s+des\s+ministres\b|vu\b)", re.I)
    ENACTING = re.compile(r"\bdont\s+la\s+teneur\s+suit\b", re.I)
    SIGNATURE = re.compile(r"^fait\s+[àa]\b", re.I)

    def __init__(self, language: str | None, *args):
        super().__init__(*args)
        self.region = "front"  # front, contents, preamble, body, endmatter
        self.region_node: Node | None = None  # the open contents, preamble or notice
        self.open: list[tuple[int, Node]] = []  # open divisions with their rank
        self.listed: list[tuple[int, str]] = []  # the contents' divisions with their rank and locator
        self.titled: dict[tuple[str, str], tuple[int, str, str, str]] = {}  # (parent, title) -> division
        self.article: Node | None = None
        self.awaiting: Node | None = None  # a division whose title may be on the next heading
        self.caption: Node | None = None
        self.named: set[int] = set()  # the leaves of division and article headings
        self.enacted = False
        self.last_article: tuple[tuple[int, ...], str] | None = None
        self.counts: dict[str, int] = {}
        if language not in (None, "fr"):
            # French only, so far: another language's edition is refused, never read by these patterns.
            message = (
                f"No structure rules for aa-ohada/uniform_act in {language}: this layout is not supported yet"
            )
            self.issues.append(Issue("error", NO_RULES, None, None, message))

    def next_number(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def put(self, node: Node, index: int) -> None:
        self.notes_to(node, False)
        self.hold(node, index)

    def owner(self) -> Node:
        return self.article or (self.open[-1][1] if self.open else self.region_node or self.root)

    def region_opens(self, region: str, kind: str, locator: str, leaf: Leaf) -> Node:
        self.region, self.article, self.open = region, None, []
        self.region_node = self.add(self.root, kind, locator, leaf)
        return self.region_node

    def division_of(self, text: str) -> re.Match | None:
        """A division heading, never words in an alinéa ("Section 2 du présent chapitre …")."""
        found = OHADA_DIVISION.match(text)
        return found if found and len(text) <= 300 and not text.endswith((".", ";", ",")) else None

    def locator(self, found: re.Match, within: list[tuple[int, str]]) -> tuple[int, str, str]:
        """A division's rank, kind and locator, qualified by the division of lower rank it is in."""
        rank, kind, token = OHADA_DIVISIONS[found.group(1).upper()]
        parent = next((locator for r, locator in reversed(within) if r < rank), None)
        number = found.group(2)
        own = f"{token}_{number if re.fullmatch(r'[\d-]+', number) else slug(number)}"  # chap_2-1, as art_2-1
        return rank, kind, f"{parent}__{own}" if parent else own

    def place(self, index: int, leaf: Leaf) -> None:
        unit, text = self.unit(leaf), clean(leaf.text)
        heading_unit = unit.get("kind") == "heading"
        awaiting, self.awaiting = self.awaiting, None
        if leaf.role in ("caption", "table"):
            self.table(index, leaf)
            return
        if self.region == "endmatter":
            self.put(self.region_node, index)
            return
        if self.region == "body" and self.SIGNATURE.match(text):
            node = self.region_opens("endmatter", "notice", f"notice_{self.next_number('notice')}", leaf)
            self.put(node, index)
            return
        if self.region in ("front", "contents") and self.TITLE.match(text):
            self.root.heading = self.root.heading or text  # the Act's title, which ends the contents
            self.region, self.region_node = "front", None
            self.named.add(index)  # on the cover and again before the preamble
            self.put(self.root, index)
            return
        if self.region == "front" and self.CONTENTS.match(text):
            self.region_opens("contents", "contents", "contents", leaf).heading = text
            self.put(self.region_node, index)
            return
        if self.region in ("front", "contents") and self.PREAMBLE.match(text):
            self.put(self.region_opens("preamble", "preamble", "preamble", leaf), index)
            return
        division = self.division_of(text)
        article = OHADA_ARTICLE.match(text)
        if self.region == "contents" and not article:
            self.contents_entry(index, leaf, division)
            return
        if self.region in ("front", "preamble") and not (
            division or article or (self.enacted and heading_unit)
        ):
            self.put(self.region_node or self.root, index)
            self.enacted = self.enacted or (self.region == "preamble" and bool(self.ENACTING.search(text)))
            return
        if self.region != "body":
            self.region, self.region_node = "body", None
        if division:
            self.division(index, leaf, division)
        elif article:
            self.open_article(index, leaf, article, heading_unit)
        elif awaiting is not None and (heading_unit or unit.get("align") == "center"):
            awaiting.heading = text  # "LIVRE 1" then "CONSTITUTION DE LA SOCIETE COMMERCIALE"
            self.named.add(index)
            self.put(awaiting, index)
        elif heading_unit and (listed := self.listed_as(text)):
            self.unnumbered(index, leaf, text, *listed)
        elif heading_unit:
            self.article = None  # a heading that groups the articles after it
            self.put(self.owner(), index)
        elif self.article is not None:
            self.alinea(index, leaf, text)
        else:
            self.issue("warning", "outside_article", leaf, f"“{text[:40]}…” is outside any article")
            self.put(self.owner(), index)

    def contents_entry(self, index: int, leaf: Leaf, found: re.Match | None) -> None:
        contents = self.region_node
        if found is None:
            self.put(contents, index)
            return
        rank, _, target = self.locator(found, self.listed)
        while self.listed and self.listed[-1][0] >= rank:
            self.listed.pop()
        self.listed.append((rank, target))
        entry = self.add(contents, "contents_entry", f"contents__entry_{len(contents.children) + 1}", leaf)
        entry.label, entry.target = clean(leaf.text)[: found.end(2)], target
        self.put(entry, index)
        title = folded(re.sub(r"\s+\d{1,3}$", "", found.group(3)))  # without its page number
        if title:
            parent = target.rsplit("__", 1)[0] if "__" in target else ""
            self.titled[(parent, title)] = (
                rank,
                OHADA_DIVISIONS[found.group(1).upper()][1],
                target,
                entry.label,
            )

    def listed_as(self, text: str) -> tuple[int, str, str, str] | None:
        """The division the SOMMAIRE lists with this title, within one of the open divisions."""
        title = folded(text)
        for parent in [node.locator for _, node in reversed(self.open)] + [""]:
            if (parent, title) in self.titled:
                return self.titled[(parent, title)]
        return None

    def unnumbered(
        self, index: int, leaf: Leaf, text: str, rank: int, kind: str, locator: str, listed: str
    ) -> None:
        while self.open and self.open[-1][0] >= rank:
            self.open.pop()
        parent = self.open[-1][1] if self.open else self.root
        node = self.add(parent, kind, locator, leaf, heading=text)
        self.open.append((rank, node))
        self.article = None
        self.named.add(index)
        self.put(node, index)
        message = f"“{text[:60]}” is printed without its number: the contents list it as {listed} ({locator})"
        self.issue("warning", "number_from_contents", leaf, message)

    def division(self, index: int, leaf: Leaf, found: re.Match) -> None:
        rank, kind, locator = self.locator(found, [(r, node.locator) for r, node in self.open])
        while self.open and self.open[-1][0] >= rank:
            self.open.pop()
        parent = self.open[-1][1] if self.open else self.root
        node = self.add(parent, kind, locator, leaf, label=clean(leaf.text)[: found.end(2)])
        node.heading = found.group(3).strip()
        self.open.append((rank, node))
        self.article = None
        self.awaiting = None if node.heading else node
        self.named.add(index)
        self.put(node, index)

    def open_article(self, index: int, leaf: Leaf, found: re.Match, heading_unit: bool) -> None:
        number = "1" if found.group(1).casefold() in ("premier", "1er") else found.group(1)
        label = leaf.text[: found.end(1)]
        parent = self.open[-1][1] if self.open else self.root
        self.article = self.add(parent, "article", f"art_{number}", leaf, label=label)
        self.named.add(index)
        self.notes_to(self.article, True)
        if heading_unit or not found.group(2):
            self.article.heading = (found.group(2) or "").strip()
            self.hold(self.article, index)
        else:  # "Article 198 : A peine de nullité …": the alinéa starts after the colon
            item = OHADA_ITEM.match(found.group(2))
            alinea = self.add(
                self.article,
                "paragraph",
                f"{self.article.locator}__al_1",
                leaf,
                label=item.group(1) if item else "",
            )
            alinea.trim[index] = len(leaf.text[: found.start(2)].encode())
            self.article.opens_at = leaf.start
            self.hold(alinea, index)
        order = tuple(int(n) for n in number.split("-"))
        if self.last_article and order < self.last_article[0]:
            self.issue("warning", "article_order", leaf, f"{label} follows {self.last_article[1]}")
        self.last_article = (order, label)

    def alinea(self, index: int, leaf: Leaf, text: str) -> None:
        article = self.article
        number = sum(1 for child in article.children if child.kind == "paragraph") + 1
        item = OHADA_ITEM.match(text)
        node = self.add(
            article, "paragraph", f"{article.locator}__al_{number}", leaf, label=item.group(1) if item else ""
        )
        self.put(node, index)
        # A paragraph beginning in lower case may go on from the one before it across a page break; a
        # list's item ("les relations entre associés ;") and a numbered one ("a) dont …") always may.
        if text[:1].islower() and not item and self.unit(leaf).get("kind") != "list_item":
            self.issue(
                "warning",
                "lower_case_alinea",
                leaf,
                f"“{text[:40]}…” begins in lower case: if it goes on from the alinéa before it, join them, "
                f"or the alinéas after it in {article.label} are numbered one too many",
            )

    def table(self, index: int, leaf: Leaf) -> None:
        caption, self.caption = self.caption, None
        if leaf.role == "table" and caption is not None:
            first = self.leaves[caption.leaves[0]]
            if (first.page, first.unit) == (leaf.page, leaf.unit):
                self.hold(caption, index)
                return
        owner = self.owner()
        self.notes_to(owner, False)
        number = self.next_number("table:" + owner.locator)
        node = self.add(owner, "table", f"{owner.locator}__table_{number}", leaf)
        if leaf.role == "caption":
            node.heading, self.caption = leaf.text, node
        self.hold(node, index)

    def repeatable(self) -> set[int]:
        """Division and article headings repeat on other pages ("Section 1 - Dispositions générales"), and
        so do the unnumbered headings between articles ("Principe", "Rémunération"): only a heading that
        opens its page may be a running head."""
        below = {i for i, leaf in enumerate(self.leaves) if leaf.unit != 0}
        return super().repeatable() | self.named | below

    def build(self) -> None:
        super().build()
        for node in self.root.walk():
            if node.kind == "contents_entry" and node.target not in self.locators:
                self.issue(
                    "warning",
                    "contents_unmatched",
                    self.leaves[node.leaves[0]],
                    f"The contents list {node.label}, but the text has no {node.target}",
                )


# --- the article families (ARTICLE_STYLES): articles and their paragraphs ----------------------------

# Ordinal parts of the French editions: "PREMIERE PARTIE : DES DROITS ET DES DEVOIRS".
FRENCH_ORDINALS = {
    "premiere": "1", "deuxieme": "2", "troisieme": "3", "quatrieme": "4", "cinquieme": "5", "sixieme": "6",
}  # fmt: skip
ONE = ("premier", "1er", "primeiro", "unico", "único")  # "Article premier", "Artigo único": article 1
# "(a)", "a)" and ECOWAS's and Mozambique's "a.", "i.": an item's printed letter or roman number.
ROMAN_LEVEL = re.compile(r"^\(?((?:x{0,3})(?:ix|iv|v?i{1,3}|v))[.)](?=\s)")
LETTER_LEVEL = re.compile(r"^\(?([a-z])[.)](?=\s)")
# Angola's heading on the line after "ARTIGO 1.º", alone or before the article's first words.
BRACKETED_HEADING = re.compile(r"^\(([^()]{1,200})\)(?=\s|$)", re.S)
# An amending article's words before the text it quotes: "… que passam a ter a seguinte redação:".
INTRODUCES_QUOTATION = re.compile(r"\bredac?[çc][ãa]o\s*:\s*$", re.I)
# The closing mark ending a quotation whose opening mark was not printed: "… resultar prejuízo efetivo".".
QUOTATION_ENDS = re.compile(r"[»\"”]\s*[.;,]?\s*$")
# ECOWAS's directives and regulations close with the place and date, then the Chairperson's name: "DONE AT
# ABUJA, THIS 19TH DAY …", "DONE IN FREETOWN …", "FAIT À FREETOWN …", "FEITO EM FREETOWN …".
ECOWAS_SIGNATURE = re.compile(
    r"^(?:in\s+(?:faith|witness)\s+whereof\b|done\s+(?:at|in)\b|fait\s+[àa]\b|feito\s+em\b|[HS]\.\s?E\.\s)",
    re.I,
)


@dataclass(frozen=True)
class Edition:
    """One language edition of an article family: its divisions, by rank, and how a provision opens."""

    divisions: tuple[tuple[str, int, str, str], ...]  # (printed word, rank, kind, token)
    words: tuple[str, ...] = ("ARTICLE", "Article", "Art.")
    provision: str = "article"  # or "section": Cameroon's English text prints "SECTION 7:"


@dataclass(frozen=True)
class ArticleStyle:
    """What an article family prints (ArticleBuilder): the editions calibrated, each a language with its
    words; whether every unit of an article is an alinéa (French drafting) or its paragraphs are
    numbered; how the title, the closing words, any stamp on every page and any annex after the closing
    words are printed; and, for an amending law (Cape Verde's), its quoted text and the law it republishes."""

    rules_id: str
    family: str  # as an error names it: "aa-au/charter"
    editions: dict[str, Edition]
    title: re.Pattern
    signature: re.Pattern
    alineas: bool = False
    paragraph: re.Pattern = re.compile(r"^(\d{1,2})\.(?=\s)")  # "1." (or Cameroon's "(1)")
    title_units: tuple[str, ...] = ("heading",)
    running_head: re.Pattern | None = None
    annex: re.Pattern | None = None  # "Anexo I": (number, title on the same line)
    annex_units: tuple[str, ...] = ("heading",)  # where an annex's name opens it (in capitals if no heading)
    # The line after the annex's name that titles it though it is no heading: the law it republishes
    # ("REPUBLICAÇÃO" then "Lei nº 42/VIII/2013, de 17 de setembro").
    annex_title: re.Pattern | None = None
    annex_articles: bool = False  # an annex's divisions and articles are read, qualified by it
    next_act: re.Pattern | None = None  # after an annex, the next act's title (else the family's title form)
    ordinal_opens: bool = False  # "Artigo 4.º Revogação …" opens an article by its ordinal sign
    quotations: bool = False  # "… a seguinte redação:" then the quoted text: a quotation, never the law's own
    unnumbered_divisions: bool = False  # "Subsecção" printed without its number, numbered by its place


ARTICLE_STYLES = {
    AU_TREATY: ArticleStyle(
        AU_TREATY,
        "aa-au/charter, protocol or convention",
        {
            "en": Edition(
                (
                    ("PART", 0, "part", "part"),
                    ("CHAPTER", 1, "chapter", "chap"),
                    ("SECTION", 2, "division", "dvs"),
                )
            ),
            "fr": Edition(
                (
                    ("PARTIE", 0, "part", "part"),
                    ("CHAPITRE", 1, "chapter", "chap"),
                    ("SECTION", 2, "division", "dvs"),
                )
            ),
            "pt": Edition(
                (
                    ("PARTE", 0, "part", "part"),
                    ("CAPÍTULO", 1, "chapter", "chap"),
                    ("SECÇÃO", 2, "division", "dvs"),
                ),
                ("ARTIGO", "Artigo", "Art."),
            ),
        },
        title=re.compile(
            r"^(?:african\s+charter\b|protocol\s+(?:to|on|relating)\b|charte\s+africaine\b|protocole\s+relatif\b"
            r"|carta\s+africana\b|protocolo\s+relativo\b|african\s+union\s+convention\b"
            r"|convention\s+de\s+l['’]\s*union\s+africaine\b|conven[çc][ãa]o\s+da\s+uni[ãa]o\s+africana\b)",
            re.I,
        ),
        signature=re.compile(
            r"^(?:adopted\s+by\b|done\s+at\b|in\s+(?:witness|faith)\s+whereof\b|adopt[ée]e?\s+par\b|fait\s+[àa]\b"
            r"|feito\s+em\b|adoptad[oa]\s+(?:pel[ao]|em)\b)",  # "ADOPTADA PELA …"
            re.I,
        ),
    ),
    ECOWAS_ACT: ArticleStyle(
        ECOWAS_ACT,
        "aa-ecowas/supplementary_act",
        {"en": Edition((("PART", 0, "part", "part"), ("CHAPTER", 1, "chapter", "chap")))},
        title=re.compile(r"^supplementary\s+act\b", re.I),
        # The signatures open with the closing formula, or, where it is not printed, the first "H. E."
        signature=re.compile(r"^(?:in\s+(?:faith|witness)\s+whereof\b|done\s+at\b|H\.\s?E\.\s)", re.I),
        running_head=re.compile(r"^CEDEAO\s+ECOWAS\b\s*"),
    ),
    ECOWAS_DIRECTIVE: ArticleStyle(
        ECOWAS_DIRECTIVE,
        "aa-ecowas/directive",
        {
            "en": Edition((("PART", 0, "part", "part"), ("CHAPTER", 1, "chapter", "chap"))),
            "pt": Edition(
                (("PARTE", 0, "part", "part"), ("CAPÍTULO", 1, "chapter", "chap")),
                ("ARTIGO", "Artigo", "Art."),
            ),
        },
        title=re.compile(r"^(?:directive|diretiva|directiva)\s+c\s*/\s*dir\b", re.I),
        signature=ECOWAS_SIGNATURE,
        running_head=re.compile(r"^CEDEAO\s+ECOWAS\b\s*"),
    ),
    ECOWAS_REGULATION: ArticleStyle(
        ECOWAS_REGULATION,
        "aa-ecowas/regulation",
        {
            "en": Edition((("PART", 0, "part", "part"), ("CHAPTER", 1, "chapter", "chap"))),
            "fr": Edition((("PARTIE", 0, "part", "part"), ("CHAPITRE", 1, "chapter", "chap"))),
        },
        title=re.compile(r"^(?:regulation|r[èe]glement)\s+c\s*/\s*reg\b", re.I),
        signature=ECOWAS_SIGNATURE,
        running_head=re.compile(r"^CEDEAO\s+ECOWAS\b\s*"),
    ),
    CI_LAW: ArticleStyle(
        CI_LAW,
        "ci/law",
        {
            "fr": Edition(
                (
                    ("TITRE", 0, "title", "title"),
                    ("CHAPITRE", 1, "chapter", "chap"),
                    ("SECTION", 2, "division", "dvs"),
                )
            )
        },
        title=re.compile(r"^loi\s+n\s*[°o]", re.I),
        signature=re.compile(r"^fait\s+[àa]\b", re.I),
        alineas=True,
        title_units=("heading", "paragraph"),
    ),
    CM_LAW: ArticleStyle(
        CM_LAW,
        "cm/law",
        {
            "en": Edition(
                (("PART", 0, "part", "part"), ("CHAPTER", 1, "chapter", "chap")), ("SECTION",), "section"
            ),
            "fr": Edition(
                (
                    ("TITRE", 0, "title", "title"),
                    ("CHAPITRE", 1, "chapter", "chap"),
                    ("SECTION", 2, "division", "dvs"),
                ),
                ("ARTICLE", "Article"),
            ),
        },
        title=re.compile(r"^(?:law\s+n|loi\s+n\s*[°o]|relating\s+to\b|relative\s+[àa]\b)", re.I),
        signature=re.compile(r"^yaound[ée]\s*,?\s+(?:le|the)\b", re.I),
        paragraph=re.compile(r"^\((\d{1,2})\)(?=\s)"),
        running_head=re.compile(
            r"^PR[ÉE]SIDENCE\s+DE\s+LA\s+R[ÉE]PUBLIQUE\s+PRESIDENCY\s+OF\s+THE\s+REPUBLIC\b.*$", re.S
        ),
    ),
    AO_LAW: ArticleStyle(
        AO_LAW,
        "ao/law",
        {
            "pt": Edition(
                (
                    ("TÍTULO", 0, "title", "title"),
                    ("CAPÍTULO", 1, "chapter", "chap"),
                    ("SECÇÃO", 2, "division", "dvs"),
                    ("SUBSECÇÃO", 3, "division", "subdvs"),
                ),
                ("ARTIGO", "Artigo", "Art."),
            )
        },
        title=re.compile(r"^lei\s+n\.?\s*[º°o]", re.I),
        signature=re.compile(r"^vista\s+e\s+aprovada\b", re.I),
    ),
    MZ_LAW: ArticleStyle(
        MZ_LAW,
        "mz/law",
        {
            "pt": Edition(
                (
                    ("TÍTULO", 0, "title", "title"),
                    ("CAPÍTULO", 1, "chapter", "chap"),
                    ("SECÇÃO", 2, "division", "dvs"),
                    ("SUBSECÇÃO", 3, "division", "subdvs"),
                ),
                ("ARTIGO", "Artigo", "Art."),
            )
        },
        # "Lei n.º 13/2026", alone or before its date ("Lei n.º 14/2026 de 1 de Julho Havendo …"); the
        # issue's summary lists each with a colon ("Lei n.º 13/2026: Aprova …").
        title=re.compile(r"^lei\s+n\.?\s*[º°o]\s*\d{1,3}/\d{4}(?:$|\s+de\s+\d)", re.I),
        title_units=("heading", "paragraph"),
        signature=re.compile(r"^aprovada\s+pela\s+assembleia\s+da\s+rep[úu]blica\b", re.I),
        annex=re.compile(
            r"^anexo(?:\s+([IVXLC]{1,6}|\d{1,2}|[ÚU]NICO))?(?!\w)\s*[-–—:.]?\s*(.*)$", re.I | re.S
        ),
    ),
    CV_LAW: ArticleStyle(
        CV_LAW,
        "cv/law",
        {
            "pt": Edition(
                (
                    ("CAPÍTULO", 1, "chapter", "chap"),
                    ("SECÇÃO", 2, "division", "dvs"),
                    ("SUBSECÇÃO", 3, "division", "subdvs"),
                ),
                ("ARTIGO", "Artigo", "Art."),
            )
        },
        # "Lei nº 120/IX/2021" alone in a heading, as the reading may space it ("Lei nº 121 /IX//2021"); never
        # the republished law's "Lei nº 42/VIII/2013, de 17 de setembro".
        title=re.compile(r"^lei\s+n\.?\s*[º°o]\.?\s*\d{1,4}\s*/+\s*[IVXLC]{1,6}\s*/+\s*\d{4}$", re.I),
        # "Aprovada em 11 de fevereiro de 2021.", then the President of the Assembly, "Promulgada em …",
        # "Publique-se." and the signatures.
        signature=re.compile(r"^aprovad[ao]\s+em\s+\d{1,2}\s+de\b", re.I),
        annex=re.compile(
            r"^(?:anexo(?:\s+([IVXLC]{1,6}|\d{1,2}|[ÚU]NICO))?|republica[çc][ãa]o)(?!\w)\s*[-–—:.]?\s*(.*)$",
            re.I | re.S,
        ),
        annex_units=("heading", "paragraph"),  # "REPUBLICAÇÃO Lei nº 133/V/2001, de 22 de janeiro, …"
        annex_title=re.compile(r"^lei\s+n\.?\s*[º°o]", re.I),
        annex_articles=True,
        # The next act's title, or the issuing body's heading above it ("CONSELHO DE MINISTROS" then
        # "Decreto-lei nº 21/2021").
        next_act=re.compile(
            r"^(?:lei|decreto-lei)\s+n\.?\s*[º°o]\.?\s*\d{1,4}\s*/+\s*(?:[IVXLC]{1,6}\s*/+\s*)?\d{4}$", re.I
        ),
        ordinal_opens=True,
        quotations=True,
        unnumbered_divisions=True,
    ),
    SN_LAW: ArticleStyle(
        SN_LAW,
        "sn/law",
        {
            "fr": Edition(
                (
                    ("TITRE", 0, "title", "title"),
                    ("CHAPITRE", 1, "chapter", "chap"),
                    ("SECTION", 2, "division", "dvs"),
                )
            )
        },
        title=re.compile(r"^loi\s+n\s*[°o]", re.I),
        # The enacting formula printed after the last article, unnumbered, then "Fait à Dakar, le …".
        signature=re.compile(
            r"^(?:la\s+pr[ée]sente\s+loi\s+sera\s+ex[ée]cut[ée]e\s+comme\s+loi\s+de\s+l|fait\s+[àa]\s)", re.I
        ),
        alineas=True,
    ),
    BF_LAW: ArticleStyle(
        BF_LAW,
        "bf/law",
        {
            "fr": Edition(
                (
                    ("TITRE", 0, "title", "title"),
                    ("CHAPITRE", 1, "chapter", "chap"),
                    ("SECTION", 2, "division", "dvs"),
                )
            )
        },
        title=re.compile(r"^loi\s+n\s*[°o]", re.I),
        # "La présente loi sera exécutée comme loi de l'Etat" is the last article here, numbered.
        signature=re.compile(r"^ainsi\s+fait\s+et\s+d[ée]lib[ée]r[ée]\b", re.I),
        alineas=True,
    ),
}


class ArticleBuilder(Builder):
    """A text of articles, in a family's style (ARTICLE_STYLES): the issue's or cover's front matter;
    the title; everything after it to the first division or article, the preamble ("HAVE AGREED AS
    FOLLOWS", "dont la teneur suit", "a seguinte"); divisions nesting by rank, each qualified by the
    division it is in because numbering restarts in each (part_ii__chap_1), titled on the same line or
    the next heading; articles numbered through the text (art_12, art_2-1 inserted after it, "premier"
    and "único" art_1), their heading the words after the number in a heading ("ARTICLE 3 : COMPETENCE
    DE LA COUR"), the bracketed line after it ("(Objecto)") or the heading after it ("Article 2" then
    "Scope of application"), their first words in a paragraph unit ("Art. 2. — La présente loi …") the
    article's own. In French drafting every later unit is an alinéa (art_10__al_2), as OHADA's;
    otherwise numbered paragraphs ("1.", Cameroon's "(1)"), lettered items ("(a)", "a)", "a.") and roman
    ones ("(i)", "i.") nest (art_7__para_1__subpara_a, cited art. 7(1)(a)), and an unnumbered unit stays
    in the innermost open one. A unit opening with the family's closing words ("Fait à …", "Vista e
    aprovada …") opens the closing notice, which holds the rest of the issue but for the law's own
    annexes printed after its signatures (Mozambique's "Anexo I": annex_i), and in Cape Verde the law
    an amending law republishes in one ("REPUBLICAÇÃO"), whose divisions and articles restart and are
    read as the body's, qualified by it (annex_1__chap_i, annex_1__art_1). An amending article's quoted
    text ("… a seguinte redação:" then «Artigo 2.º […] …», to its closing mark or, where none was
    printed, the amending law's next article) is a quotation of it (art_2__quot_1), holding its words.
    A stamp printed on every page (Cameroon's, ECOWAS's logo text) is reported, for the reviewer to
    remove. Another language's edition is refused, never read by these patterns."""

    def __init__(self, style: ArticleStyle, language: str | None, *args):
        super().__init__(*args)
        self.style = style
        only = next(iter(style.editions.values())) if len(style.editions) == 1 else None
        # A document without its language is read by a family's one edition, as OHADA's French one; a
        # family of several cannot tell which, and asks for it.
        self.edition = style.editions.get(language) if language else only
        self.region = "front"  # front, preamble, body, endmatter
        self.region_node: Node | None = None
        self.open: list[tuple[int, Node]] = []
        self.provision: Node | None = None
        self.levels: list[tuple[int, Node]] = []  # the open numbered paragraphs, by level
        self.awaiting: Node | None = None  # a division whose title may be on the next heading
        self.heading_due: Node | None = None  # an article whose heading may be on the next line
        self.caption: Node | None = None
        self.named: set[int] = set()
        self.unlettered: dict[str, list[Leaf]] = {}
        self.last: tuple[tuple[int, ...], str] | None = None
        self.counts: dict[str, int] = {}
        self.base: Node = self.root  # what divisions and articles open in: the document, or an annex
        self.rest_of_issue = False  # after the next act's title, nothing is the law's
        self.quotation: Node | None = None  # the text an amending article quotes, while it is open
        self.marks: int | None = None  # the quotation's « not yet closed by », or None where it printed none
        self.introduces: Node | None = None  # the part whose words end "… a seguinte redação:"
        if self.edition is None:
            message = (
                f"No structure rules for {style.family} in {language}: this layout is not supported yet"
                if language
                else f"{style.family} is read in {', '.join(style.editions)}: set the document's language"
            )
            self.issues.append(Issue("error", NO_RULES, None, None, message))
            self.edition = next(iter(style.editions.values()))  # the text is held, never published
        words = "|".join(re.escape(w) for w, *_ in self.edition.divisions)
        ordinals = "|".join(FRENCH_ORDINALS)
        # The number in figures, roman numerals or words ("Chapitre premier", "Section première"), then
        # any separators before the title: "CHAPITRE II.- Commission …", "Chapitre premier. - Dispositions".
        self.division_pattern = re.compile(
            rf"^(?:({ordinals})\s+({words})|({words})(?:\s+|(?=\d))(\d{{1,3}}(?:-\d{{1,2}})?|[IVXLC]{{1,6}}|"
            rf"PREMI[EÈ]RE?|1ERE?|1RE|PR[ÉE]LIMINAIRE|UNIQUE|[ÚU]NIC[OA]))(?!\w)(\s*(?:[-–—:.]+\s*)*)(.*)$",
            re.S | re.I,
        )
        self.ranks = {
            unicodedata.normalize("NFC", w).upper(): (r, k, t) for w, r, k, t in self.edition.divisions
        }
        provisions = "|".join(re.escape(w) for w in self.edition.words)
        self.provision_pattern = re.compile(
            rf"^(?:{provisions})\s*(\d{{1,4}}(?:-\d{{1,3}}){{0,3}}|premier|1er|primeiro|[úu]nico)(?:\s*\.?\s*[º°]|er)?"
            rf"(?![\w-])(\s*(?:[.:\-–—]+\s*)*)(.*)$",
            re.S | re.I if self.edition.provision == "article" else re.S,
        )

    def next_number(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def put(self, node: Node, index: int) -> None:
        self.notes_to(node, False)
        self.hold(node, index)

    def owner(self) -> Node:
        if self.quotation is not None:
            return self.quotation
        if self.levels:
            return self.levels[-1][1]
        return self.provision or (self.open[-1][1] if self.open else self.region_node or self.root)

    def place(self, index: int, leaf: Leaf) -> None:
        self.read(index, leaf)
        # "… a seguinte redação:" ending a unit of an article: the text it quotes is next.
        introduces = self.style.quotations and self.quotation is None and self.provision is not None
        self.introduces = (
            self.owner() if introduces and INTRODUCES_QUOTATION.search(clean(leaf.text)) else None
        )

    def read(self, index: int, leaf: Leaf) -> None:
        unit, text = self.unit(leaf), clean(leaf.text)
        heading_unit = unit.get("kind") == "heading"
        awaiting, self.awaiting = self.awaiting, None
        heading_due, self.heading_due = self.heading_due, None
        introduced, self.introduces = self.introduces, None
        if leaf.role in ("caption", "table"):
            self.table(index, leaf)
            return
        if self.style.running_head and (stamp := self.style.running_head.match(text)):
            # An error: the stamp's words are in the unit's text until the reviewer removes them, and a label
            # or offset read past them is only as good as that guess (findings 2026-11-16, item 45).
            self.issue(
                "error",
                "running_head",
                leaf,
                f"“{text[: stamp.end()][:60]}” is the stamp printed on every page: remove it, or it is part of "
                f"{self.owner().label or self.owner().locator}",
            )
            text = text[stamp.end() :].strip()
            if not text:
                self.put(self.owner(), index)
                return
        if introduced is not None and (text.startswith("«") or self.provision_pattern.match(text)):
            self.open_quotation(index, text, introduced)
            return
        if self.quotation is not None and self.quoted(index, leaf, text, heading_unit):
            return
        if self.region == "endmatter" and not self.reads_annex(index, text, unit, awaiting):
            self.endmatter(index, leaf, text, heading_unit, awaiting)
            return
        if self.region == "body" and self.style.signature.match(text):
            self.region, self.provision, self.levels, self.open = "endmatter", None, [], []
            self.region_node = self.add(self.root, "notice", f"notice_{self.next_number('notice')}", leaf)
            self.put(self.region_node, index)
            return
        if (
            self.region == "front"
            and not self.root.heading
            and unit.get("kind") in self.style.title_units
            and self.style.title.match(text)
        ):
            self.root.heading = text
            self.named.add(index)
            self.put(self.root, index)
            self.region = "preamble"
            return
        division = self.division_of(text, heading_unit)
        provision = self.provision_of(text, heading_unit)
        if self.region in ("front", "preamble") and not (division or provision):
            if self.region == "preamble" and self.region_node is None:
                self.region_node = self.add(self.root, "preamble", "preamble", leaf)
            self.put(self.region_node or self.root, index)
            return
        if self.region in ("front", "preamble"):
            self.region, self.region_node = "body", None
        if division:
            self.division(index, leaf, division)
        elif provision:
            self.open_provision(index, leaf, provision, heading_unit, text)
        elif awaiting is not None and (heading_unit or unit.get("align") == "center"):
            awaiting.heading = text  # "CHAPTER I" then "HUMAN AND PEOPLES' RIGHTS"
            self.named.add(index)
            self.put(awaiting, index)
        elif heading_due is not None and (found := BRACKETED_HEADING.match(text)):
            heading_due.heading = found.group(1).strip()  # "ARTIGO 1.º" then "(Objecto)"
            self.named.add(index)
            rest = text[found.end() :].strip()  # "(Entrada em vigor) A presente lei …"
            level, number, label = self.numbered(rest) if rest and not self.style.alineas else (0, "", "")
            if level == 1:
                sub = self.open_level(1, number, label, leaf)
                sub.trim[index] = len(leaf.text[: leaf.text.index(rest)].encode())
                heading_due.opens_at = leaf.start
                self.put(sub, index)
            else:
                self.put(heading_due, index)
        elif heading_due is not None and heading_unit:
            heading_due.heading = text  # "Article 2" then "Scope of application of electronic commerce"
            self.named.add(index)
            self.put(heading_due, index)
        elif self.provision is not None:
            self.inside(index, leaf, text, unit)
        else:
            self.issue("warning", "outside_article", leaf, f"“{text[:40]}…” is outside any article")
            self.put(self.owner(), index)

    def open_quotation(self, index: int, text: str, parent: Node) -> None:
        """The text an amending article quotes after "… a seguinte redação:", the articles it inserts or
        replaces as printed («Artigo 2.º […] …»): words of the article (art_2__quot_1), never the law's
        own articles."""
        number = sum(1 for child in parent.children if child.kind == "quotation") + 1
        self.quotation = self.add(parent, "quotation", f"{parent.locator}__quot_{number}", self.leaves[index])
        self.marks = 0 if text.startswith("«") else None
        self.hold_quoted(index, text)

    def quoted(self, index: int, leaf: Leaf, text: str, heading_unit: bool) -> bool:
        """A unit of the open quotation, held by it; False for a unit after its end where no closing mark
        was printed: the amending law's next article ("Artigo 3.º" after article 2's quotation), or the
        closing words."""
        if self.style.signature.match(text):
            where = self.quotation.parent.label or self.quotation.parent.locator
            self.issue(
                "warning",
                "quotation_unclosed",
                leaf,
                f"The text {where} quotes has no end before the closing words: it holds everything to them",
            )
            self.quotation = None
            return False
        if self.marks is None and (found := self.provision_of(text, heading_unit)):
            raw = found.group(1)
            following = str(self.last[0][0] + 1) if self.last else "1"
            if ("1" if folded(raw) in [folded(w) for w in ONE] else raw) == following:
                self.quotation = None
                return False
        self.hold_quoted(index, text)
        return True

    def hold_quoted(self, index: int, text: str) -> None:
        """A quoted unit, which ends the quotation if it closes its «, or, where no « was printed, leaves
        a closing mark open ("… resultar prejuízo efetivo".")."""
        self.put(self.quotation, index)
        if self.marks is not None:
            self.marks += text.count("«") - text.count("»")
            ends = self.marks <= 0
        else:
            ends = QUOTATION_ENDS.search(text) is not None and (
                text.count('"') % 2 == 1
                or text.count("»") > text.count("«")
                or text.count("”") > text.count("“")
            )
        if ends:
            self.quotation = None

    def reads_annex(self, index: int, text: str, unit: dict, awaiting: Node | None) -> bool:
        """Whether a unit after the closing words is the law an annex republishes, read as the body is:
        not the annex's name or title, another annex, the next act or that law's own closing words."""
        if self.base is self.root or self.titles(awaiting, text, unit):
            return False
        return not (
            self.annex_name(text, unit)
            or self.next_act(index, text, unit)
            or self.style.signature.match(text)
        )

    def annex_locator(self, index: int, number: str) -> str:
        """An annex by its printed number, or by its place where it prints none."""
        number = number or str(self.counts.get("annex", 0) + 1)
        return f"annex_{number if number.isdigit() else slug(number)}"

    def titles(self, awaiting: Node | None, text: str, unit: dict) -> bool:
        """Whether a unit is the title of the annex just named: a heading ("Anexo I" then "Glossário"), or
        the law it republishes ("REPUBLICAÇÃO" then "Lei nº 42/VIII/2013, de 17 de setembro"), never the
        republished law's first division or article."""
        if awaiting is None or awaiting.kind != "annex":
            return False
        heading_unit = unit.get("kind") == "heading"
        if self.style.annex_articles and (
            self.division_of(text, heading_unit) or self.provision_of(text, heading_unit)
        ):
            return False
        return heading_unit or (
            self.style.annex_title is not None and self.style.annex_title.match(text) is not None
        )

    def annex_name(self, text: str, unit: dict) -> re.Match | None:
        """An annex's name before the next act in the issue: in a heading, or in capitals opening a
        paragraph ("REPUBLICAÇÃO Lei nº 133/V/2001, de 22 de janeiro, …")."""
        if not self.style.annex or self.rest_of_issue or unit.get("kind") not in self.style.annex_units:
            return None
        found = self.style.annex.match(text)
        if found and unit.get("kind") != "heading" and not text.split()[0].isupper():
            return None
        return found

    def next_act(self, index: int, text: str, unit: dict) -> bool:
        """After the law's annexes, the next act in the issue: its title, or the issuing body's heading
        printed above it ("CONSELHO DE MINISTROS" then "Decreto-lei nº 21/2021")."""
        if self.rest_of_issue or self.region_node is None or self.region_node.kind != "annex":
            return False
        pattern = self.style.next_act or self.style.title
        if unit.get("kind") in self.style.title_units and pattern.match(text):
            return True
        if self.style.next_act is None or unit.get("kind") != "heading":
            return False
        after = next((leaf for leaf in self.leaves[index + 1 :] if leaf.role != "note"), None)
        return (
            after is not None
            and after.role == "text"
            and self.unit(after).get("kind") in self.style.title_units
            and pattern.match(clean(after.text)) is not None
        )

    def endmatter(self, index: int, leaf: Leaf, text: str, heading_unit: bool, awaiting: Node | None) -> None:
        """After the closing words: the notice they open holds the rest of the issue, except, where a
        family prints them, the law's annexes after its signatures ("Anexo I" then "Glossário"), each an
        annex of the document, whose divisions and articles are read where it republishes a law (Cape
        Verde's "REPUBLICAÇÃO"), to that law's own closing words; the next act's title after them opens a
        notice of its own, and nothing after it is the law's."""
        unit = self.unit(leaf)
        if found := self.annex_name(text, unit):
            own = self.annex_locator(index, found.group(1) or "")
            self.next_number("annex")
            label = text[: len(text) - len(found.group(2))].strip(" :.-–—")
            node = self.add(self.root, "annex", own, leaf, label=label, heading=found.group(2).strip())
            self.region_node, self.awaiting = node, None if node.heading else node
            self.named.add(index)
            self.open, self.provision, self.levels, self.last = [], None, [], None
            self.base = node if self.style.annex_articles else self.root
        elif self.titles(awaiting, text, unit):
            awaiting.heading = text
            self.named.add(index)
        elif self.next_act(index, text, unit):
            self.base, self.open, self.provision, self.levels = self.root, [], None, []
            self.region_node = self.add(self.root, "notice", f"notice_{self.next_number('notice')}", leaf)
            self.rest_of_issue = True
        elif self.base is not self.root and self.style.signature.match(text):
            # The republished law's own closing words: the annex holds them and its signatures.
            self.base, self.open, self.provision, self.levels = self.root, [], None, []
        self.put(self.region_node, index)

    def division_of(self, text: str, heading_unit: bool) -> tuple[int, str, str, str, str] | None:
        """A division heading (rank, kind, token, number, title), never words in a paragraph: a heading
        may end with a full stop ("Section II. - Attributions de la Commission."), a paragraph only after
        that heading form, its number, a full stop and a dash ("Chapitre II. – Recommandé électronique.");
        and either opens with the word as printed, never in lower case ("chapitre 2 du titre II de la
        présente loi" cites one). Where a family prints one without its number ("Subsecção" alone in a
        heading), it is a division numbered by its place."""
        found = self.division_pattern.match(text)
        word = unicodedata.normalize("NFC", text).upper()
        if not found and self.style.unnumbered_divisions and heading_unit and word in self.ranks:
            return *self.ranks[word], "", ""
        if (
            not found
            or len(text) > 300
            or not text[:1].isupper()
            or text.endswith((";", ","))
            or (text.endswith(".") and not heading_unit and not re.match(r"\s*\.\s*[-–—]", found.group(5)))
        ):
            return None
        if found.group(1):
            word, number = found.group(2), FRENCH_ORDINALS[folded(found.group(1))]
        else:
            word, number = found.group(3), found.group(4)
            if folded(number) in ("premier", "premiere", "1er", "1ere", "1re"):
                number = "1"
        rank, kind, token = self.ranks[unicodedata.normalize("NFC", word).upper()]
        return rank, kind, token, number, found.group(6).strip()

    def division(self, index: int, leaf: Leaf, found: tuple[int, str, str, str, str]) -> None:
        rank, kind, token, number, title = found
        while self.open and self.open[-1][0] >= rank:
            self.open.pop()
        parent = self.open[-1][1] if self.open else self.base
        printed = clean(leaf.text)
        if not number:  # "Subsecção", then "Subsecção II": the first is numbered by its place
            number = str(
                1 + sum(1 for c in parent.children if c.locator.rsplit("__", 1)[-1].startswith(f"{token}_"))
            )
            self.issue(
                "warning",
                "unnumbered_division",
                leaf,
                f"“{printed[:40]}” is printed without its number: read as number {number} by its place",
            )
        own = f"{token}_{number if re.fullmatch(r'[\d-]+', number) else slug(number)}"
        within = parent.locator if parent is not self.root else ""
        node = self.add(parent, kind, f"{within}__{own}" if within else own, leaf)
        node.label = (printed[: len(printed) - len(title)] if title else printed).strip(" :.-–—")
        node.heading = title
        self.open.append((rank, node))
        self.provision, self.levels = None, []
        self.awaiting = None if title else node
        self.named.add(index)
        self.put(node, index)

    def provision_of(self, text: str, heading_unit: bool) -> re.Match | None:
        """An article's opening: in a heading, its number alone or with its heading; in a paragraph,
        only with the separator printed after the number, so a sentence citing one is not one, or where a
        family drafts so, the ordinal sign ("Artigo 4.º Revogação …", "Artigo 44.º (Finalidades) Os …")."""
        found = self.provision_pattern.match(text)
        if not found or (not heading_unit and found.group(3) and not found.group(2).strip()):
            ordinal = (
                found and self.style.ordinal_opens and re.search("[º°]", text[found.end(1) : found.start(2)])
            )
            return found if ordinal else None
        return found

    def open_provision(self, index: int, leaf: Leaf, found: re.Match, heading_unit: bool, text: str) -> None:
        """``found`` matched ``text``: the leaf's words, past any page stamp. Its label and the offset of its
        first words are read from that same text, placed in the leaf where it ends."""
        raw = found.group(1)
        # Where ``text`` starts in the leaf: it is the leaf's own words, edges trimmed and a stamp cut off.
        at = leaf.text.rfind(text)
        at = at if at >= 0 else max(0, len(leaf.text.rstrip()) - len(text))
        number = "1" if folded(raw) in [folded(w) for w in ONE] else raw
        kind = self.edition.provision
        token = "sec" if kind == "section" else "art"
        # A section's label is its printed number, as the Commonwealth Acts' are ("8": cited s. 8); an
        # article's, its printed opening ("ARTICLE 7", "Art. 2"), as OHADA's.
        label = raw if kind == "section" else text[: found.end(1)].strip()
        parent = self.open[-1][1] if self.open else self.base
        own = f"{token}_{number}"  # an annex's articles restart: annex_1__art_1
        locator = own if self.base is self.root else f"{self.base.locator}__{own}"
        node = self.add(parent, kind, locator, leaf, label=label)
        self.provision, self.levels = node, []
        self.named.add(index)
        self.notes_to(node, True)
        rest = found.group(3)
        if heading_unit or not rest:
            node.heading = rest.strip()
            self.hold(node, index)
            self.heading_due = None if node.heading else node
        else:  # "Art. 2. — La présente loi …": the article's first words, after its number
            offset = len(leaf.text[: at + found.start(3)].encode())
            if self.style.ordinal_opens and (bracket := BRACKETED_HEADING.match(rest)):
                # "Artigo 44.º (Finalidades) Os códigos …": its heading, then the article's first words
                node.heading, rest = bracket.group(1).strip(), rest[bracket.end() :].lstrip()
                offset = len(leaf.text.encode()) - len(rest.encode())
            elif self.style.ordinal_opens:
                self.issue(
                    "warning",
                    "heading_in_words",
                    leaf,
                    f"{label} has no heading apart from its words (“{rest[:40]}…”): if it opens with its "
                    "heading, split the heading off",
                )
            if not rest:
                self.hold(node, index)
            elif self.style.alineas:
                alinea = self.add(node, "paragraph", f"{node.locator}__al_1", leaf, label=self.item(rest))
                alinea.trim[index], node.opens_at = offset, leaf.start
                self.hold(alinea, index)
            elif (numbered := self.style.paragraph.match(rest)) is not None:
                sub = self.open_level(1, numbered.group(1), rest[: numbered.end()], leaf)
                sub.trim[index], node.opens_at = offset, leaf.start
                self.hold(sub, index)
            else:
                self.hold(node, index)
        order = tuple(int(n) for n in number.split("-"))
        if self.last and order < self.last[0]:
            self.issue("warning", "article_order", leaf, f"{label} follows {self.last[1]}")
        self.last = (order, label)

    def item(self, text: str) -> str:
        found = OHADA_ITEM.match(text)
        return found.group(1) if found else ""

    def inside(self, index: int, leaf: Leaf, text: str, unit: dict) -> None:
        """A unit of the open article: an alinéa, or a numbered paragraph or item, or words of the
        innermost one open."""
        provision = self.provision
        if self.style.alineas:
            number = sum(1 for child in provision.children if child.kind == "paragraph") + 1
            node = self.add(
                provision, "paragraph", f"{provision.locator}__al_{number}", leaf, label=self.item(text)
            )
            self.put(node, index)
            return
        level, number, label = self.numbered(text)
        if level:
            self.put(self.open_level(level, number, label, leaf), index)
            return
        owner = self.owner()
        if unit.get("kind") == "list_item":  # an item whose letter the reading did not keep
            self.unlettered.setdefault(owner.locator, []).append(leaf)
        self.put(owner, index)

    def numbered(self, text: str) -> tuple[int, str, str]:
        """A unit's level and number: 1 a numbered paragraph, 2 a lettered item, 3 a roman one (0: none).
        "(i)", "(v)" and "(x)" after "(h)", "(u)" and "(w)" go on the letters; after any other letter they
        are roman, inside it ("a) Órgãos:" then "i. Conselho Nacional …")."""
        if found := self.style.paragraph.match(text):
            return 1, found.group(1), text[: found.end()]
        letter, roman = LETTER_LEVEL.match(text), ROMAN_LEVEL.match(text)
        last = next((n.label for lvl, n in reversed(self.levels) if lvl == 2), "")
        continues = letter and last and ord(letter.group(1)) == ord(number_of(last)[-1:] or "`") + 1
        if (
            roman
            and not continues
            and (len(roman.group(1)) > 1 or letter is None or last or self.levels_at(3))
        ):
            return 3, roman.group(1), text[: roman.end()]
        if letter:
            return 2, letter.group(1), text[: letter.end()]
        if roman:
            return 3, roman.group(1), text[: roman.end()]
        return 0, "", ""

    def levels_at(self, level: int) -> bool:
        return any(lvl == level for lvl, _ in self.levels)

    def open_level(self, level: int, number: str, label: str, leaf: Leaf) -> Node:
        while self.levels and self.levels[-1][0] >= level:
            self.levels.pop()
        parent = self.levels[-1][1] if self.levels else self.provision
        if self.edition.provision == "section":
            kind = {1: "subsection", 2: "paragraph", 3: "subparagraph"}[level]
        else:
            kind = {1: "paragraph", 2: "subparagraph", 3: "subparagraph"}[level]
        node = self.add(
            parent, kind, f"{parent.locator}__{BODY_TOKENS[kind]}_{number}", leaf, label=label.strip()
        )
        self.levels.append((level, node))
        return node

    def table(self, index: int, leaf: Leaf) -> None:
        caption, self.caption = self.caption, None
        if leaf.role == "table" and caption is not None:
            first = self.leaves[caption.leaves[0]]
            if (first.page, first.unit) == (leaf.page, leaf.unit):
                self.hold(caption, index)
                return
        owner = self.owner()
        self.notes_to(owner, False)
        node = self.add(
            owner, "table", f"{owner.locator}__table_{self.next_number('table:' + owner.locator)}", leaf
        )
        if leaf.role == "caption":
            node.heading, self.caption = leaf.text, node
        self.hold(node, index)

    def repeatable(self) -> set[int]:
        below = {i for i, leaf in enumerate(self.leaves) if leaf.unit != 0}
        return super().repeatable() | self.named | below

    def build(self) -> None:
        super().build()
        if self.quotation is not None:
            where = self.quotation.parent.label or self.quotation.parent.locator
            self.issue(
                "warning",
                "quotation_unclosed",
                self.leaves[self.quotation.leaves[0]],
                f"The text {where} quotes has no end: it holds everything after it",
            )
        for locator, leaves in self.unlettered.items():
            node = self.locators[locator]
            where = node.label or locator
            self.issue(
                "warning",
                "unlettered_items",
                leaves[0],
                f"{len(leaves)} item{'s' if len(leaves) > 1 else ''} of {where} {'have' if len(leaves) > 1 else 'has'} "
                "no printed letter in the reading: if the page prints (a), (b) …, set each one's number",
            )


# The regional bodies (RegionalBuilder): their divisions in French, and in English where an edition prints them.
REGIONAL_FRENCH = (
    ("LIVRE", 0, "part", "book"),
    ("PARTIE", 0, "part", "part"),
    ("TITRE", 1, "title", "title"),
    ("CHAPITRE", 2, "chapter", "chap"),
    ("SECTION", 3, "division", "dvs"),
    ("SOUS-SECTION", 4, "division", "subdvs"),
    ("PARAGRAPHE", 5, "division", "subdvs"),
)
REGIONAL_ENGLISH = (
    ("PART", 0, "part", "part"),
    ("TITLE", 1, "title", "title"),
    ("CHAPTER", 2, "chapter", "chap"),
    ("SECTION", 3, "division", "dvs"),
    ("SUB-SECTION", 4, "division", "subdvs"),
)
# "Fait à Dakar, le 24 juin 2016 …", "Fait, le …", "N'DJAMENA, le …", "Done in Yaoundé, on …".
REGIONAL_SIGNATURE = re.compile(
    r"^(?:fait\s*(?:,|[àa]\b|en\s)|done\s+(?:at|in|on)\b|in\s+(?:witness|faith)\s+whereof\b|en\s+foi\s+de\s+quoi\b"
    r"|(?-i:[A-Z][A-Za-zÉÈé'’-]{2,24}),\s*(?:le|the|on)\s+\d{1,2}(?:er|st|nd|rd|th)?\s+\w+\.?\s+(?:19|20)\d\d\b)",
    re.I,
)
# "ANNEXE I : LISTE DES TEXTES", "Annexe 1.2", "ANNEXE VIII-3", "Annexe n°5", "ANNEXE A L'INSTRUCTION N° …".
REGIONAL_ANNEX = re.compile(
    r"^(?:annexe?s?|appendice|appendix)(?:\s+(?:n\s*[°ºo]\s*)?((?:[IVXLC]{1,6}|\d{1,2})(?:[.-]\d{1,2}){0,2}|[A-H](?=\s*(?:[:.–-]|$))))?"
    r"(?![\w'’])\s*[-–—:.]?\s*(.*)$",
    re.I | re.S,
)
ARTICLE_STYLES |= {
    AA_UEMOA: ArticleStyle(
        AA_UEMOA,
        "aa-uemoa",
        {"fr": Edition(REGIONAL_FRENCH)},
        title=re.compile(
            r"^(?:(?:instruction|d[ée]cision|directive|r[èe]glement|avis|circulaire|arr[êe]t[ée])\s+n\s*[°ºo]"
            r"|loi(?:-cadre|\s+cadre|\s+uniforme)?[\s¹\d]+(?:portant|relative|sur)\b|loi\s+uniforme\b)",
            re.I,
        ),
        signature=REGIONAL_SIGNATURE,
        alineas=True,
        annex=REGIONAL_ANNEX,
        annex_articles=True,
        quotations=True,
    ),
    AA_CIMA: ArticleStyle(
        AA_CIMA,
        "aa-cima",
        {"fr": Edition(REGIONAL_FRENCH)},
        title=re.compile(r"^(?:r[èe]glement|circulaire|d[ée]cision)\s+n\s*[°ºo]", re.I),
        signature=REGIONAL_SIGNATURE,
        alineas=True,
        annex=REGIONAL_ANNEX,
        quotations=True,
    ),
    AA_CEMAC: ArticleStyle(
        AA_CEMAC,
        "aa-cemac",
        {"fr": Edition(REGIONAL_FRENCH), "en": Edition(REGIONAL_ENGLISH)},
        title=re.compile(
            r"^(?:r[èe]glement|directive|acte\s+additionnel|regulation|additional\s+act)\s+n\s*[°ºo]", re.I
        ),
        signature=REGIONAL_SIGNATURE,
        alineas=True,
        annex=REGIONAL_ANNEX,
        annex_articles=True,
        quotations=True,
    ),
    AA_TREATY: ArticleStyle(
        AA_TREATY,
        "aa-uemoa or aa-oapi/treaty, agreement or charter",
        {"fr": Edition(REGIONAL_FRENCH), "en": Edition(REGIONAL_ENGLISH)},
        title=re.compile(
            r"^(?:trait[ée]\b|accord\s+de\b|convention\b|statuts\b|annexe\s+[àa]\s+la\s+convention\b"
            r"|bangui\s+agreement\b|agreement\b|treaty\b)",
            re.I,
        ),
        signature=REGIONAL_SIGNATURE,
        alineas=True,
        annex=REGIONAL_ANNEX,
        annex_articles=True,
    ),
}
REGIONAL_CONTENTS = re.compile(
    r"^(?:s\s?o\s?m\s?m\s?a\s?i\s?r\s?e|table\s+des\s+mati[èe]res|(?:table\s+of\s+)?contents|summary)\s*[.:]?$",
    re.I,
)
REGIONAL_OWN = re.compile(
    r"^(?:le|la)\s+pr[ée]sente?\s+(?:r[èe]glement|instruction|d[ée]cision|directive)\b", re.I
)
REGIONAL_ANNEXED = re.compile(
    r"^annexe?\s+(?:au\s+r[èe]glement|[àa]\s+(?:la\s+(?:directive|d[ée]cision|circulaire)|l['’]instruction)"
    r"|to\s+(?:the\s+)?(?:regulation|directive))\b",
    re.I,
)
RULE_LINE = re.compile(r"^[*_\-–—.\s]{3,}$")
REGIONAL_PREAMBLE = re.compile(r"^pr[ée]ambule?\b", re.I)
# The words before a text that amends another quotes its articles: "L'article 12 est modifié comme suit :", "Le
# Code des assurances est modifié et complété par les dispositions suivantes :".
REGIONAL_AMENDS = re.compile(
    r"\b(?:modifi|compl[ée]t|remplac|r[ée]dig|abrog|ins[ée]r|ajout|libell)\w*\b.{0,400}?[:.–—-]?\s*:\s*[«“\"]?\s*$",
    re.I | re.S,
)


class RegionalBuilder(ArticleBuilder):
    """The regional bodies' texts of articles, which print besides ArticleBuilder's shapes: a "SOMMAIRE" before the
    body; an article whose colon the reading lost, where its number is the one expected next; annexes in the
    body's own place, before or without closing words; and the articles of the Code or instruction a text amends,
    quoted to its own next article. A letter or notice that prints no article is one document."""

    def __init__(self, style: ArticleStyle, language: str | None, *args):
        super().__init__(style, language, *args)
        # "Sous-section 2.2. - Secret professionnel" as well as "Section 2-1".
        self.division_pattern = re.compile(
            self.division_pattern.pattern.replace(r"(?:-\d{1,2})?|[IVXLC]", r"(?:[-.]\d{1,2})?|[IVXLC]"),
            self.division_pattern.flags,
        )
        self.plural = re.compile(
            self.provision_pattern.pattern.replace(r")\s*(\d", r")s\s*(\d", 1), self.provision_pattern.flags
        )
        self.titled: tuple[Node, int] | None = None  # the division the line before titled, and that line
        self.contents_start, self.contents_end = self.contents_run()

    def key(self, index: int) -> tuple | None:
        """What a line opens, as the contents and the body both print it."""
        leaf = self.leaves[index]
        if leaf.role != "text":
            return None
        text, heading = clean(leaf.text), self.unit(leaf).get("kind") == "heading"
        if division := self.division_of(text, True):
            return division[2], slug(division[3])
        found = super().provision_of(text, heading)
        return ("art", folded(found.group(1))) if found else None

    def contents_run(self) -> tuple[int, int]:
        """Where the contents open and end: at the body's own first division or article, which is the second line
        naming it where the contents list it in lines, and the first where they are a table."""
        start = next(
            (
                i
                for i, f in enumerate(self.leaves)
                if f.role == "text" and REGIONAL_CONTENTS.match(clean(f.text))
            ),
            -1,
        )
        if start < 0 or any(self.key(i) for i in range(start) if self.key(i) and self.key(i)[0] == "art"):
            return -1, -1
        first = next((i for i in range(start + 1, len(self.leaves)) if self.key(i)), None)
        if first is None:
            return start, len(self.leaves)
        for index in range(first + 1, len(self.leaves)):
            leaf = self.leaves[index]
            words = leaf.role == "text" and len(leaf.text) > WORDS and not self.key(index)
            if words and not re.search(r"(?:\.\s?){4}", leaf.text):
                break  # a provision's words: the line before them was already the body's
            if self.key(index) == self.key(first) or (
                leaf.role == "text" and REGIONAL_PREAMBLE.match(clean(leaf.text)) and index - first >= 2
            ):
                return start, index
        return start, first

    def provision_of(self, text: str, heading_unit: bool) -> re.Match | None:
        found = super().provision_of(text, heading_unit)
        if found or self.region != "body" or not self.last:
            return found
        # "Article 4 Les modalités …" in a paragraph, or a heading misprinted "Articles 6 : …", after article 3 or 5.
        found = (self.plural if heading_unit else self.provision_pattern).match(text)
        expected = found and found.group(1) == str(self.last[0][0] + 1) and found.group(3)[:1].isupper()
        return found if expected else None

    def place(self, index: int, leaf: Leaf) -> None:
        if self.contents_start <= index < self.contents_end:
            if index == self.contents_start:
                self.region_node = self.add(self.root, "contents", "contents", leaf)
                self.region_node.heading = clean(leaf.text)
            if leaf.role == "text":
                self.put(self.region_node, index)
            else:
                self.table(index, leaf)
            if index == self.contents_end - 1:
                self.region_node = None
            return
        super().place(index, leaf)
        opens = self.style.quotations and self.quotation is None and self.provision is not None
        self.introduces = self.owner() if opens and REGIONAL_AMENDS.search(clean(leaf.text)) else None

    def read(self, index: int, leaf: Leaf) -> None:
        unit, text = self.unit(leaf), clean(leaf.text)
        heading = unit.get("kind") == "heading"
        if leaf.role == "text" and self.introduces is not None and self.quotation is None:
            own = self.own_next(text, heading)
            if not own and (
                text[:1] in '«“"' or self.division_of(text, heading) or self.provision_of(text, heading)
            ):
                parent, self.introduces = self.introduces, None
                self.open_quotation(index, text, parent)
                return
            if own:
                self.introduces = None
        annex = self.annex_name(text, unit) if leaf.role == "text" and self.quotation is None else None
        if (
            annex and self.region == "body" and self.heading_due is None
        ):  # "Article 6" then "Annexes" names the article
            self.region, self.provision, self.levels, self.open = "endmatter", None, [], []
        titled, self.titled = self.titled, None
        annexed = self.base is not self.root and not self.style.signature.match(text)
        within = (self.open or annexed) and (annexed or self.region != "endmatter")
        if leaf.role == "text" and self.provision is None and self.quotation is None and within and not annex:
            if not (
                self.division_of(text, heading)
                or self.provision_of(text, heading)
                or self.titles(self.awaiting, text, unit)
            ):
                last = self.open[-1][1] if self.open else self.base
                if titled and titled == (last, index - 1) and heading and len(text) < WORDS:
                    last.heading = f"{last.heading} {text}"  # a title printed over several lines
                    self.titled = (last, index)
                    self.put(last, index)
                    return
                if RULE_LINE.match(text) or (
                    annexed and (self.awaiting is None or self.awaiting is self.base)
                ):
                    self.put(last, index)  # a line of asterisks; an annexed manual's words in no article
                    return
        awaiting = self.awaiting
        super().read(index, leaf)
        if heading and awaiting is not None and awaiting.kind != "annex" and awaiting.heading == text:
            self.titled = (awaiting, index)

    def division(self, index: int, leaf: Leaf, found: tuple[int, str, str, str, str]) -> None:
        """A division's heading printed again at the head of a later page is a running head the reading kept."""
        rank, _, token, number, title = found
        if title and leaf.unit == 0:
            for depth, node in self.open:
                same = node.locator.rsplit("__", 1)[-1] == f"{token}_{self.numbered_division(number)}"
                if depth == rank and same and folded(node.heading) == folded(title):
                    self.issue(
                        "warning",
                        "running_head",
                        leaf,
                        f"“{clean(leaf.text)[:60]}” is printed again at the head of this page: remove it",
                    )
                    self.put(self.owner(), index)
                    return
        super().division(index, leaf, found)

    @staticmethod
    def numbered_division(number: str) -> str:
        return number if re.fullmatch(r"[\d-]+", number) else slug(number)

    def own_next(self, text: str, heading: bool) -> bool:
        """Whether a line is the amending text's own next article: the next number, or one of those after it whose
        words are the text's own ("ARTICLE 3 : Le présent règlement sera publié …", where no article 2 is printed)."""
        found = self.provision_of(text, heading)
        if not (found and self.last and found.group(1).isdigit()):
            return False
        ahead = int(found.group(1)) - self.last[0][0]
        return ahead == 1 or (1 < ahead <= 3 and REGIONAL_OWN.match(found.group(3)) is not None)

    def quoted(self, index: int, leaf: Leaf, text: str, heading_unit: bool) -> bool:
        if self.style.signature.match(text) or self.own_next(text, heading_unit):
            self.quotation = None
            return False
        self.hold_quoted(index, text)
        return True

    def hold_quoted(self, index: int, text: str) -> None:
        """The Code's quoted articles go on to the regulation's own next article, whatever marks they print; others
        end at the mark that closes their own."""
        if self.style.rules_id == AA_CIMA or self.marks is None:
            self.put(self.quotation, index)
            return
        super().hold_quoted(index, text)

    def next_act(self, index: int, text: str, unit: dict) -> bool:
        return False  # each of these texts is published alone: a title among its annexes is the annex's

    def endmatter(self, index: int, leaf: Leaf, text: str, heading_unit: bool, awaiting: Node | None) -> None:
        """The annex's name printed again at the head of its next page goes on with it; "ANNEXES" over them all is
        their heading."""
        found = self.annex_name(text, self.unit(leaf))
        node = self.region_node
        if found and node is not None and node.kind == "annex" and found.group(1):
            if node.locator == self.annex_locator(index, found.group(1)):
                self.put(node, index)
                return
        super().endmatter(index, leaf, text, heading_unit, awaiting)

    def annex_locator(self, index: int, number: str) -> str:
        """The unnumbered "ANNEXES" over them all, or the manual annexed to a regulation, printed before its own
        "ANNEXE 1" is "annex"."""
        if number or self.counts.get("annex"):
            return super().annex_locator(index, number)
        later = (self.leaves[i] for i in range(index + 1, len(self.leaves)))
        names = (self.annex_name(clean(leaf.text), self.unit(leaf)) for leaf in later if leaf.role == "text")
        first = any(found and found.group(1) == "1" for found in names)
        return "annex" if first else super().annex_locator(index, number)

    def annex_name(self, text: str, unit: dict) -> re.Match | None:
        """After the closing words a paragraph names the annex too: "Annexe au Règlement N° 03/24 portant …"."""
        found = super().annex_name(text, unit)
        unnamed = self.region == "endmatter" and not self.counts.get("annex")
        if found or not unnamed or not REGIONAL_ANNEXED.match(text):
            return found
        return self.style.annex.match(text)

    def build(self) -> None:
        super().build()
        words = "|".join(re.escape(w) for w in self.edition.words)
        opens = re.compile(rf"^(?:{words})\s*(?:\d{{1,3}}|premier|1er)\b", re.I)
        for notice in (node for node in self.root.children if node.kind == "notice"):
            held = [self.leaves[i] for i in notice.leaves if self.leaves[i].role == "text"]
            articles = [leaf for leaf in held if opens.match(clean(leaf.text))]
            if len(articles) >= 2:
                self.issue(
                    "warning",
                    "another_text",
                    articles[0],
                    f"{len(articles)} articles are printed after the closing words (“{clean(articles[0].text)[:40]}”): "
                    "another text, or an annex whose name was not read",
                )
        if any(node.kind == self.edition.provision for node in self.root.walk()):
            self.missing_articles()
            return
        lines = [leaf for leaf in self.leaves if leaf.role == "text" and opens.match(clean(leaf.text))]
        if len(lines) >= 2:
            self.issue(
                "error",
                "provisions_missing",
                lines[0],
                f"No article was found, though {len(lines)} lines open with one's number (“{lines[0].text[:24]}…”)",
            )

    def missing_articles(self) -> None:
        """Numbers the body's articles skip ("Article 25" then "Article 29"): a page or a heading the reading lost, or
        a misprint. A text amending the insurance code prints only the articles it changes."""
        if self.style.rules_id == AA_CIMA:
            return
        before = 0
        for node in self.root.walk():
            found = re.search(r"(?:^|__)art_(\d+)$", node.locator) if node.kind == "article" else None
            if not found or node.locator.startswith("annex"):
                continue
            number = int(found.group(1))
            if 1 < number - before <= 20 and before:
                skipped = f"{before + 1}" if number - before == 2 else f"{before + 1} to {number - 1}"
                # An article whose words all stand in its points holds none itself: the note goes to the first of those.
                held = next((index for inner in node.walk() for index in inner.leaves), None)
                leaf = self.leaves[held] if held is not None else self.leaves[0]
                self.issue(
                    "warning", "missing_article", leaf, f"{node.label} follows {before}: {skipped} not found"
                )
            before = max(before, number)


# --- judgment-paragraphs-1 ---------------------------------------------------------------------------

# "JUDGMENT", "RULING", "LEAD JUDGMENT DELIVERED BY …", "DISSENTING OPINION OF …", "JUDGMENT (Delivered
# by …)": an opinion, its type and, when printed, who wrote it.
OPINION = re.compile(
    r"^(?:(lead(?:ing)?|majority|concurring|dissenting|minority)\s+)?(judge?ment|ruling|opinion)\.?"
    r"(?:\s+of\s+the\s+court|\s+(?:of|by|(?:delivered|read|written)\s+by)\s+(.+?))?"
    r"(?:\s*\(\s*(?:delivered|read|written)\s+by\s*:?\s*(.+?)\s*\))?\s*:?$",
    re.I | re.S,
)
OPINION_TYPES = {"leading": "lead", "majority": "lead", "minority": "dissenting"}  # else the word itself
ORDERS_NOTHING = ("concurring", "dissenting")  # the orders are the lead opinion's or the court's
DELIVERED = re.compile(r"^\(?\s*(?:delivered|read|written)\s+by\s*:?\s*(.+?)\s*\)?$", re.I | re.S)
ORDER = re.compile(
    r"^(?:(?:the\s+)?(?:final\s+)?orders?(?:\s+of\s+(?:the\s+)?court)?|disposition)\s*[.:]?$", re.I
)
REASONS = re.compile(r"^for\s+(?:all\s+)?(?:these|those|the(?:\s+foregoing|\s+above)?)\s+reasons\b", re.I)
BRACKETED = re.compile(r"^\[(\d{1,4}[A-Za-z]?)\](?=\s|$)")
DOTTED = re.compile(r"^(\d{1,3}[A-Za-z]?)\.(?=\s|$)")
BARE = re.compile(r"^(\d{1,4}[A-Za-z]?)(?=\s|$)")  # a number the reviewer set beside the words: "12"


class JudgmentBuilder(Builder):
    """A judgment or ruling. What comes before the first opinion is its header (court, case number,
    parties, coram, date): one notice, whose words are reviewed before any field read from them is
    trusted. Each opinion holds its paragraphs: "[12]", or "12." where no paragraph number is printed
    in brackets, opens one at level 0 or no level, and so does a number the reviewer set beside the
    words; unnumbered words, indented quotations and items numbered within a paragraph are its
    leaves, and headings are the opinion's cross-headings. "ORDER", "DISPOSITION" or "For these
    reasons …" opens the operative orders, which a concurring or dissenting opinion never holds: an
    ORDER heading there is the court's own."""

    def __init__(self, serialized: Serialized, units: dict):
        super().__init__(serialized, units)
        self.header: Node | None = None
        self.opinion: Node | None = None
        self.paragraph: Node | None = None
        self.order: Node | None = None
        self.caption: Node | None = None
        self.last: dict[str, tuple[int, str]] = {}  # each opinion's last paragraph number and label
        self.item = 0  # the last item numbered within the open paragraph
        self.counts: dict[str, int] = {}
        # Where a paragraph number is printed in brackets, "12." numbers an item, never a paragraph.
        self.bracketed = any(
            leaf.role == "text" and BRACKETED.match(leaf.text) and not self.unit(leaf).get("level")
            for leaf in self.leaves
        )

    def next_number(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def qualified(self, own: str) -> str:
        """The first opinion's paragraphs and orders are unqualified; a later opinion's carry its locator."""
        later = self.opinion is not None and self.opinion.locator != "op_1"
        return f"{self.opinion.locator}__{own}" if later else own

    def owner(self, leaf: Leaf) -> Node:
        if self.order or self.paragraph or self.opinion:
            return self.order or self.paragraph or self.opinion
        if self.header is None:
            self.header = self.add(self.root, "notice", "header", leaf)
        return self.header

    def put(self, node: Node, index: int) -> None:
        self.notes_to(node, False)
        self.hold(node, index)

    def build(self) -> None:
        super().build()
        if self.leaves and not self.counts.get("op"):
            self.issue(
                "warning",
                "no_opinion",
                self.leaves[0],
                "No JUDGMENT, RULING or opinion heading and no paragraph number in brackets: "
                "the text before any orders is all header",
            )

    def place(self, index: int, leaf: Leaf) -> None:
        if leaf.role in ("caption", "table"):
            self.table(index, leaf)
            return
        unit, text = self.unit(leaf), clean(leaf.text)
        level, heading_unit = unit.get("level"), unit.get("kind") == "heading"
        marked = heading_unit or unit.get("align") == "center"
        opinion = OPINION.match(text) if len(text) <= 200 else None
        if opinion and (marked or text[: opinion.end(2)].isupper()):
            self.open_opinion(index, leaf, opinion)
            return
        if ORDER.match(text) and (marked or text.isupper()):
            self.open_order(index, leaf, text)
            return
        delivered = DELIVERED.match(text) if len(text) <= 200 else None
        open_ = self.opinion
        if delivered and open_ and open_.heading and not (open_.author or open_.children or self.order):
            open_.author = delivered.group(1)  # "JUDGMENT" then "(Delivered by …)"
            self.put(open_, index)
            return
        number = self.number(leaf, unit, text, level)
        if number:
            self.open_paragraph(index, leaf, *number)
            return
        ordering = open_ is not None and open_.label not in ORDERS_NOTHING and self.order is None
        if REASONS.match(text) and not level and ordering:
            self.open_order(index, leaf, "")
            return
        if heading_unit and self.order is None:
            self.paragraph = None  # a cross-heading: the opinion goes on, its paragraph ends
        self.put(self.owner(leaf), index)

    def number(self, leaf: Leaf, unit: dict, text: str, level) -> tuple[str, str] | None:
        """The (number, label) of the paragraph a unit opens; None for words within the open node."""
        if level:  # indented: a quotation or a list within the paragraph
            return None
        found = BRACKETED.match(text)
        if not found and re.fullmatch(r"\d{1,4}[A-Za-z]?", clean(unit.get("marker") or "")):
            found = BARE.match(text)
        if found:
            return found.group(1), found.group(0)
        found = DOTTED.match(text)
        if not found or self.bracketed or self.opinion is None or self.order is not None:
            return None
        value, last = int(re.match(r"\d+", found.group(1)).group(0)), self.last.get(self.opinion.locator)
        if level == 0 or last is None or value > last[0]:
            return found.group(1), found.group(0)
        if value not in (1, self.item + 1):
            self.issue(
                "warning",
                "paragraph_order",
                leaf,
                f"“{found.group(0)}” follows paragraph {last[1]}: held in it as a numbered item; "
                "set its level to 0 if it is a paragraph",
            )
        self.item = value
        return None

    def new_opinion(self, leaf: Leaf, kind: str, author: str) -> Node:
        locator = f"op_{self.next_number('op')}"
        self.opinion = self.add(self.root, "opinion", locator, leaf, label=kind, author=author)
        self.paragraph = self.order = None
        return self.opinion

    def open_opinion(self, index: int, leaf: Leaf, found: re.Match) -> None:
        named = (found.group(1) or ("ruling" if found.group(2).casefold() == "ruling" else "")).casefold()
        # A plain "JUDGMENT" or "OPINION" first is the lead opinion; a later one's type is not printed.
        kind = OPINION_TYPES.get(named, named) or ("" if self.counts.get("op") else "lead")
        node = self.new_opinion(leaf, kind, (found.group(3) or found.group(4) or "").strip())
        node.heading = clean(leaf.text)
        self.put(node, index)

    def open_order(self, index: int, leaf: Leaf, heading: str) -> None:
        """The operative orders: within the open lead opinion or ruling, else the court's own."""
        if self.opinion is not None and self.opinion.label in ORDERS_NOTHING:
            self.opinion = None
        self.paragraph = None
        parent, prefix = self.opinion or self.root, self.qualified("")
        locator = self.qualified(f"order_{self.next_number('order:' + prefix)}")
        self.order = self.add(parent, "order", locator, leaf, heading=heading)
        self.put(self.order, index)

    def open_paragraph(self, index: int, leaf: Leaf, number: str, label: str) -> None:
        if self.opinion is None:
            self.new_opinion(leaf, "", "")  # numbered paragraphs with no opinion heading before them
        value, last = int(re.match(r"\d+", number).group(0)), self.last.get(self.opinion.locator)
        if last is not None and value < last[0]:
            self.issue("warning", "paragraph_order", leaf, f"Paragraph {label} follows paragraph {last[1]}")
        self.last[self.opinion.locator] = (value, label)
        self.order, self.item = None, 0
        locator = self.qualified(f"para_{slug(number)}")
        self.paragraph = self.add(self.opinion, "paragraph", locator, leaf, label=label)
        self.put(self.paragraph, index)

    def table(self, index: int, leaf: Leaf) -> None:
        caption, self.caption = self.caption, None
        if leaf.role == "table" and caption is not None:
            first = self.leaves[caption.leaves[0]]
            if (first.page, first.unit) == (leaf.page, leaf.unit):
                self.hold(caption, index)
                return
        owner = self.owner(leaf)
        self.notes_to(owner, False)
        number = self.next_number("table:" + owner.locator)
        node = self.add(owner, "table", f"{owner.locator}__table_{number}", leaf)
        if leaf.role == "caption":
            node.heading, self.caption = leaf.text, node
        self.hold(node, index)
