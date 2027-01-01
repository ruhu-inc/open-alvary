"""Rwanda's Official Gazette: an issue split into its languages, its instruments and their articles.

Since about 2008 the Gazette prints each law or order in three columns side by side, Kinyarwanda,
English and French, article against article; earlier issues print the three versions one after
another. Every page measured so far has a text layer, so the text is taken from it (positions and
all, in the sealed container) and checked, not read again by OCR.

From an issue this module gives, for each language, its lines in reading order with their page and
position; then each instrument (title, number, date and pages in each language); then each
instrument's structure (titles, chapters, sections, articles and paragraphs), checked across the
three languages; and finally a reading per instrument and language in the shape the workbench
reviews.
"""

import math
import re
import statistics
import unicodedata
from bisect import bisect_right
from collections import Counter
from difflib import SequenceMatcher
from functools import cache, lru_cache
from itertools import accumulate, pairwise

from ingestion import cited_names, gazette_layout
from schema.jurisdictions import registry

# The version of what this module makes of an issue: raised whenever its output changes, so that
# issues prepared by an older version are prepared again (BucketCollection.done).
# 2026-10-29.1: headings over two lines, more kinds, bodies known by their enacting words (orders with
# one title kept apart), notices recorded, annexes without their instrument kept, treaties' family.
# 2026-10-30.1: a file name's "57-2008" agrees with the printed "57/2008"; .2: evidence in the details file.
# 2026-11-16.1: titles as each language cites them, with the names their texts write; full title as printed.
# 2026-11-16.2: instruments of different kinds printed with the same number in one issue are two works
# (Law n° 009/2026 and an Order n° 009/2026), as are two known by the same date that each have a body.
# 2026-11-16.3: Kinyarwanda's "NO" ("and") is a word, not a number sign; a title's apostrophe is kept.
# 2026-11-16.4: one instrument its languages name by different kinds stays one ("AMABWIRIZA", "INSTRUCTIONS"),
# an instruction as English and French say; French instructions named by who gives them are recognised.
# 2026-11-17.1: an instrument an amending title names on its next line ("… PORTANT MODIFICATION DES /
# INSTRUCTIONS MINISTÉRIELLES N° 612/08.11") is not one that begins there.
# 2026-11-17.2: so too where the amending line is letter-spaced ("CO MP LE ME NTING O RG ANIC"); each
# document records its articles, and of copies sharing an id one with articles is kept (rwanda.one_per_id).
# 2026-11-17.3: only the line just above, in the same column, goes on (not another language's beside
# it); the Constitution's heading under "AMENDMENT N° 04 … OF" still begins the amendment.
# 2026-11-17.4: the copy kept for an id is chosen as before .2 (the Gazette's first): a reading's
# article count cannot tell a contents list from a body whose headings were read as a list.
# 2026-11-19.1: a version holding only its title and contents goes on under its title printed again, however
# that reprint spoils its number or date ("N°° 001/08.11", "OF 20/02/2017" for "OF 22/02/2017", "ARRÊTÉMINISTÉRIELN°",
# "N007/03") (_continued_openings); a regulation names its issuer before its number in English and French
# ("REGULATION OF THE NATIONAL BANK OF RWANDA N O 03/2017"); a page measured with fewer columns than the three
# languages printed around it is read by the nearest such page's columns whose gutter lies where its own does
# (_fewer_columns); "ARRÊTÉ :" and a minister's line ended by a comma begin the body.
# 2026-11-19.2: the Capital Market Authority's regulations open "CAPITAL MARKET REGULATION Nº11", "DIRECTIVES Nº13"
# and "AMABWIRIZA AGENGA ISOKO RY'IMIGABANE Nº 11" (Gazette n° 53 bis of 31/12/2012 gave regulation 13 in
# Kinyarwanda only, its English and French in regulation 11's), and its guidelines "GUIDELINES N°", "DIRECTIVES N°"
# and "IMIRONGO NGENDERWAHO N°", and the Financial Intelligence Unit's "DIRECTIVE N O 01/2017" (so that the French
# alone did not end the other languages' regulation before them);
# a heading printed with "‟" for its apostrophe ("PRIME MINISTER‟S ORDER") or without it ("PRIME MINISTER ORDER")
# opens its instrument; of a number printed twice the one with more figures is kept ("56/01", not "56/RYO").
# 2026-11-19.3: the Rwanda Revenue Authority's "COMMISSIONER GENERAL RULES" and "… DIRECTIVES", and a heading
# begun "DIRECTIVES", "GUIDELINES", "IMIRONGO" or "COMMISSIONER" and going on over the next line, open their
# instrument; a number's sign printed twice ("N° N°23bis/03") is read once.
# 2026-11-18.3: a version reaches back over contents only to a page where another language of its
# instrument begins (rwanda.contents_before_first).
# 2026-11-18.2: a version leaves its contents list where the column wraps the minister's line or the
# title printed again, or at its enacting words (_wrapped); a Kinyarwanda constitution names the Republic;
# a Gazette instrument's title and contents begun on the front page open it (rwanda.contents_before_first);
# each annex is titled by its own heading in its language (annex_heading); a treaty's title in English
# lowers small words a mixed-case title printed and writes "No."; a UN resolution's two title lines are one.
# 2026-11-18.1: a constitution in RLRC's extract is named by the Gazette issue it prints in its header or
# masthead, then the date in RLRC's name (rwanda.constitution_date), so it shares the Gazette copy's id.
# 2026-12-05.1: an annex's signatures page, printed after "Seen to be annexed …", is the annex's (since
# 2026-11-23, unversioned until now), and only a page of signatures is (signatures_page): no page an instrument's
# heading is printed on, however it is broken over lines; that page gives the annex no language version of its own
# (annexes); a French heading printing "ARRȆTÉ" opens its instrument.
# 2026-12-11.1: a page read as one column in a file printing two languages side by side (French and
# Kinyarwanda, before about 2008) is read by their columns (_two_languages); such a page's Document AI words
# are given to each column from its own (_correct_by_column).
# 2026-12-11.2 (review of .1): the columns taken from another page are moved to this page's own gutter
# (fitted_gutters); a page Document AI read as a table gives its cells too; a paragraph moves column only on
# two words running; a page a column of which keeps our OCR's words keeps its one_reading flag.
# 2026-12-11.3 (second review): a paragraph starts in the column holding one of its first three words; a
# table cell no column's words decide goes by its place in a full row; a cover's large-type title across
# the gutter is kept whole in its language (_whole_lines_across); versions numbered "06/1988" and
# "6/1988" are one instrument (_key).
# 2026-12-12.1 (third review): a number or a word under three letters held here and there does not move a
# paragraph (_place: "N° 32/01" kept its order's number); two titles side by side in large type, one per
# language, are not one line across (_whole_lines_across); numbers joined by a leading nought only where
# the kinds agree (_key).
# 2026-12-12.2: a page's own gutter where its rows of text say so plainly, ahead of a borrowed one fitted
# within 60 pt (_own_gutter; 17 recovered pages had theirs further off, up to about 145 pt).
# 2026-12-12.3 (fourth review): the leading-nought match joins Kinyarwanda's regulations with the
# instructions or practice direction English and French name, as the same number already did (_kinds_agree).
# 2026-12-17.1: a page whose words are all in tables is one column of them, and a "table" holding a whole page
# that is a frame round its text, or lines of text a few of which end in a figure, is read as text
# (ruled_tables.document_tables). Such a page had no column, and its words reached no document: some 600 pages
# of 84 files, 11 of them scanned pages of law text (Articles 54-56 of the 1973 constitution). A page whose
# words the layout still loses is recorded with its file and flagged on the document it belongs to
# (accounting.lost_pages, flag_lost_pages). An annex keeps a language printed in it as a table alone (annexes).
# 2026-12-18.1: a page whose text is printed sideways on a page that is not turned (pdfinfo's rot 0) is turned
# upright, either way, before its columns are measured (gazette_layout.upright); its ruling lines turn with it
# (ruled_tables.rules) and its lines are placed on the page image turned back (_box). Each printed line had been
# read as slivers one word wide, in no column or the wrong order: Law 09/2015 (Official Gazette no 16 of
# 20/04/2015, pages 1-15) reached no document, and Law 46/2015 and a signatures page in the Special issue of
# 09/12/2015 (pages 2-5, 35) came out as one annex.
# 2026-12-18.2: lines of text a few of which end in a figure are text in part of a page too, not only when they
# fill it (ruled_tables._a_table): page_table took every line from the first to the last of them, and its rows
# held the words of two languages side by side (the 1963 territorial law, pages 5-10: the French document had
# the Kinyarwanda in its cells, the Kinyarwanda document none of those pages). Such a "table" stays one where
# its amounts line up, rules cross it both ways, or its lines are set in cells. And Document AI's words of a
# table on a scanned page are matched with the table, not added again to the text beside it (correct_lines: a
# 1982 convention's contents and index printed twice). Words only one reading has are no longer lost beside a
# table, nor where the OCR was unsure of part of a run of words it read in another order (correct_lines).
# 2026-12-27.1: an instrument's title at the foot of a page in another language, or in none (a Gazette's front page
# with its contents in three languages), opens the instrument its next page goes on with (title_at_foot): the
# Kinyarwanda of Law n° 30/2005 (Official Gazette no Special bis of 31.12.2005, pages 1-8), printed whole before the
# English and the French, reached no document. A year alone on a title's last line is the title's.
PIPELINE = "2026-12-30.1"
LANGUAGES = ("rw", "en", "fr")

# Running headers and page numbers: printed on every page, not part of any instrument.
# A running header: the Gazette's name (in full, or J.O., O.G., B.O. on older issues), its number
# and date, perhaps with the page number before or after it; or a page number alone ("52", "- 52 -").
PAGE_NUMBER = r"[-–—]\s*\d{1,4}\s*[-–—]"
FURNITURE = re.compile(
    rf"^(?:{PAGE_NUMBER}\s*)?"
    r"(Official Gazette|Igazeti ya Leta|Journal Officiel|Bulletin Officiel|J\.\s?O\.?|O\.\s?G\.?|B\.\s?O\.?)"
    r"\s*.*(n[°ºᵒ*]|No\b|sp[ée]cial).*"
    r"(\d{1,2}[/.]\d{1,2}[/.]\d{4}|\d{1,2}(?:st|nd|rd|th|er)?\s+[A-Za-zÀ-ÿ]+\s+\d{4})\.?"
    rf"\s*(?:{PAGE_NUMBER})?\s*$"
    rf"|^\d{{1,4}}$|^{PAGE_NUMBER}$",
    re.I,
)

# A running head at the top of a page, however spelt, by the Gazette's name and the issue's date.
RUNNING_HEAD = re.compile(
    r"(?i)^(?:[-–—]?\s*\d{1,4}\s*[-–—]?\s*)?(?:o\w{3,9}\s+gazet\w*|igazeti|journal\s+officiel)\b"
    r".*\d{1,2}[/.]\d{1,2}[/.]\d{4}"
)
# Other words that head an instrument's contents and so end its title: Kinyarwanda's "IBIRIMO" and
# "AMASHAKIRO", and the Gazette's own "TABLE DES CONTENTS".
CONTENTS_WORDS = re.compile(r"(?i)^(?:i?birimo|amashakiro|table\s+des\s+contents)\b")

# The heading that opens an instrument, as printed in capitals in each language: its kind, then its
# number ("N° 11/2001"), or on older laws only its date ("LOI DU 19 FÉVRIER 1964", "ITEGEKO RYO KUWA
# 19 GASHYANTARE 1964"). Older kinds: decree-laws, ordinances, decrees, royal orders. A number
# printed "N° 001 BIS /2021" is the whole of it, not "001" (which is another law).
# Some PDFs print the sign with a symbol font's private character (U+F0B0): "LAW N\uf0b042/2011".
# A sign printed twice ("N° N°23bis/03", "N° Nº03/03", "N° N° 013/03") is read once (2026-11-19: the second was
# read into the number, so one version's number was "N°23bis/0" and another's "03/03" was split from it).
_NUMBER = (
    r"\s+N\s?[°ºO0\uf0b0]\.?\s*(?:N\s?[°º\uf0b0]\.?\s*)?(\S+?(?:\s*(?i:BIS|TER)\b)?(?:\s*/\s*\S+)?)(?=\s|$)"
)
# The kinds' words in each language, longest first where one begins another. A general regulation of
# the central bank is printed "AMABWIRIZA RUSANGE" and the Prime Minister's instructions "AMABWIRIZA YA
# MINISITIRI W'INTEBE" (2026-10-29: neither was recognised).
KIND_WORDS = {
    "rw": r"ITEGEKO NGENGA|ITEGEKO-TEKA|ITEGEKO|ITEKA RYA PEREZIDA|ITEKA RYA MINISITIRI W[’']INTEBE"
    r"|ITEKA RYA MINISITIRI|ITEKA RYA MINISTRI|AMABWIRIZA YA MINISITIRI W[’']INTEBE"
    r"|AMABWIRIZA YA PEREZIDA W[’']URUKIKO RW[’']IKIRENGA|AMABWIRIZA YA MINISITIRI|AMABWIRIZA RUSANGE|AMABWIRIZA"
    r"|IMIRONGO NGENDERWAHO",
    "en": r"ORGANIC LAW|DECREE-LAW|LAW|PRESIDENTIAL ORDER|PRIME MINISTER[’']S ORDER|PRIME MINISTER ORDER"
    r"|PRIME MINISTER[’']S INSTRUCTIONS?|MINISTERIAL ORDER|MINISTERIAL INSTRUCTIONS?"
    r"|PRACTICE DIRECTIONS? OF THE PRESIDENT OF THE SUPREME COURT"
    r"|PRACTICE DIRECTIONS?|COMMISSIONER GENERAL RULES|COMMISSIONER GENERAL DIRECTIVES?|CAPITAL MARKETS? REGULATIONS?|REGULATIONS?|GUIDELINES|DIRECTIVES?|INSTRUCTIONS?|DECREE|ORDINANCE",
    "fr": r"LOI ORGANIQUE|D[ÉE]CRET-LOI|ORDONNANCE-LOI|ORDONNANCE L[ÉE]GISLATIVE|LOI|ARR[ÊE]T[ÉE] PR[ÉE]SIDENTIEL"
    r"|ARR[ÊE]T[ÉE] DU PREMIER MINISTRE|ARR[ÊE]T[ÉE] MINIST[ÉE]RIEL|ARR[ÊE]T[ÉE] ROYAL"
    r"|INSTRUCTIONS? DU PREMIER MINISTRE|INSTRUCTIONS? DU PR[ÉE]SIDENT DE LA COUR SUPR[ÊE]ME"
    r"|INSTRUCTIONS? MINIST[ÉE]RIELLES?|INSTRUCTIONS? DU MINISTRE"
    r"|INSTRUCTIONS? DU REGISTRAIRE G[ÉE]N[ÉE]RAL|INSTRUCTIONS? DE L[’']AUDITEUR G[ÉE]N[ÉE]RAL"
    r"|DIRECTIVES? PRATIQUES?|R[ÈE]GLEMENTS?|INSTRUCTIONS?|DIRECTIVES?|ORDONNANCE|D[ÉE]CRET",
}
_DATED = {"rw": r"\s+R?YO\s+KU\s?WA\s+(.*\d{4})", "en": r"\s+OF\s+(.*\d{4})", "fr": r"\s+DU\s+(.*\d{4})"}
# Kinyarwanda names whose instruction or regulation it is between the kind and its number ("AMABWIRIZA
# Y'UMWANDITSI MUKURU N° 01/2010/ORG", "AMABWIRIZA YA MINISITIRI N° 001/2014").
# English and French name a regulation's issuer the same way ("REGULATION OF THE NATIONAL BANK OF RWANDA N O
# 03/2017", "RÈGLEMENT DE LA BANQUE NATIONALE DU RWANDA N° 03/2017", "RÈGLEMENTS DU DIRECTEUR GÉNÉRAL EN CHEF N°
# 006/MINES/RMB/2019"; 2026-11-19: read as a date alone, so a version was its own document or another's), only
# where a number follows. The Capital Market Authority's Kinyarwanda says what its rules govern there
# ("AMABWIRIZA AGENGA ISOKO RY'IMIGABANE Nº 11"), likewise only where a number follows.
_QUALIFIER = {
    "rw": r"(?:\s+(?:YA|Y[’'])\s*[A-ZÀ-Ý’' -]{2,60}?|\s+AGENGA\s+[A-ZÀ-Ý’' -]{2,60}?(?=\s+N\s?[°ºO0\uf0b0]\.?\s*\d))?",
    "en": r"(?:\s+OF\s+THE\s+[A-Z’' -]{2,60}?(?=\s+N\s?[°ºO0\uf0b0]\.?\s*\d))?",
    "fr": r"(?:\s+(?:DE\s+LA|DE\s+L[’']|DU|DES)\s*[A-ZÀ-Ý’' -]{2,60}?(?=\s+N\s?[°ºO0\uf0b0]\.?\s*\d))?",
}
# Some issues print the apostrophe as "‟" ("PRIME MINISTER‟S ORDER", "ITEKA RYA MINISITIRI W‟INTEBE"; Gazette n° 08
# of 24/02/2014 gave its fourteen Prime Minister's orders in French only): read as "’" where a heading is matched.
# Others, from 2018, print the circumflex of "ARRÊTÉ" as an inverted breve, "ARRȆTÉ" (U+0206): read as "Ê" there.
# Before 2026-12-05 such a French heading was not recognised, and the French text before it ran on over its
# pages (Arrêté présidentiel nº 075/01 du 25/06/2019 over nº 076/01, pages 71–138).
_HEADING_APOSTROPHE = str.maketrans({"‟": "’", "Ȇ": "Ê", "ȇ": "ê"})
OPENING = {
    language: re.compile(rf"^({words}){_QUALIFIER[language]}(?:{_NUMBER}|{_DATED[language]})")
    for language, words in KIND_WORDS.items()
}
# A line that begins a kind's words, in capitals, with no number: the heading may go on over the next
# line or two ("ARRETE" / "PRESIDENTIEL N°21/01 DU 12/7/2003 …").
KIND_HEAD = re.compile(
    r"^(?:ITEGEKO|ITEKA|AMABWIRIZA|IMIRONGO|ORGANIC|DECREE|LAW|PRESIDENTIAL|PRIME|MINISTERIAL|PRACTICE|REGULATIONS?"
    r"|INSTRUCTIONS?|DIRECTIVES?|GUIDELINES|CAPITAL|COMMISSIONER"
    r"|ORDINANCE|LOI|D[ÉE]CRET|ORDONNANCE|ARR[ÊE]T[ÉE]|R[ÈE]GLEMENTS?|THE CONSTITUTION|CONSTITUTION"
    r"|LA CONSTITUTION)\b[A-ZÀ-Ý’' -]*$"
)
# A kind's words alone on their line, the number or date on the next ("ITEKA RYA MINISITIRI W'INTEBE",
# then "N°003/03 RYO KU WA 16/01/2015 …"): read as one heading. Before 2026-10-29 such a heading was
# not recognised, and the instrument was lost in that language.
KIND_ALONE = {language: re.compile(rf"^(?:{words})\s*$") for language, words in KIND_WORDS.items()}
# A constitution is printed without a number, its heading sometimes over two lines ("THE CONSTITUTION
# OF THE" then "REPUBLIC OF RWANDA OF 2003 REVISED IN 2015").
# An amendment of it is headed so on one line ("AMENDMENT N° 02 OF 08/12/2005 OF THE CONSTITUTION OF THE
# REPUBLIC …", "IVUGURURA N° 02 RYO KUWA 08/12/2005 RY’ITEGEKO NSHINGA …").
# In every language it names the Republic: "ITEGEKO NSHINGA RYA LETA ZISHYIZE HAMWE …" is a treaty's
# article on federal states, "ITEGEKO NSHINGA N'ANDI MATEGEKO" a treaty's "constitution and other laws";
# before 2026-11-18 each was read as a constitution (a UNESCO convention, an agreement with Mozambique).
CONSTITUTION = {
    "rw": re.compile(
        r"^(?:IVUGURURW?A\s+N\s?[°º]\s*\S+\s+\S+\s+KU\s?WA\s+\S+\s+RY[’'‟]\s?)?ITEGEKO NSHINGA\s+RYA\s+REPUBU?LIKA\b"
    ),
    "en": re.compile(
        r"^(?:AMENDMENT\s+N\s?[°º]\s*\S+\s+OF\s+\S+\s+OF\s+)?(?:THE\s+)?CONSTITUTION OF THE\s+REPUBLIC\b"
    ),
    "fr": re.compile(
        r"^(?:R[ÉE]VISION\s+N\s?[°º]\s*\S+\s+DU\s+\S+\s+DE\s+)?(?:LA\s+)?CONSTITUTION DE LA\s+R[ÉE]PUBLIQUE\b"
    ),
}
CONSTITUTION_BEGUN = {
    "rw": re.compile(r"^ITEGEKO(?:\s+NSHINGA(?:\s+RYA)?)?\s*$"),
    "en": re.compile(r"^(?:THE\s+)?CONSTITUTION OF THE\s*$"),
    "fr": re.compile(r"^(?:LA\s+)?CONSTITUTION DE LA\s*$"),
}
KIND = {
    "ITEGEKO NGENGA": "organic_law",
    "ORGANIC LAW": "organic_law",
    "LOI ORGANIQUE": "organic_law",
    "ITEGEKO": "law",
    "LAW": "law",
    "LOI": "law",
    "ITEKA RYA PEREZIDA": "presidential_order",
    "PRESIDENTIAL ORDER": "presidential_order",
    "ARRÊTÉ PRÉSIDENTIEL": "presidential_order",
    "ITEKA RYA MINISITIRI W’INTEBE": "prime_ministers_order",
    "PRIME MINISTER’S ORDER": "prime_ministers_order",
    "PRIME MINISTER ORDER": "prime_ministers_order",
    "ARRÊTÉ DU PREMIER MINISTRE": "prime_ministers_order",
    "ITEKA RYA MINISITIRI": "ministerial_order",
    "MINISTERIAL ORDER": "ministerial_order",
    "ARRÊTÉ MINISTÉRIEL": "ministerial_order",
    "AMABWIRIZA": "regulations",
    "AMABWIRIZA RUSANGE": "regulations",
    "AMABWIRIZA YA MINISITIRI W’INTEBE": "instructions",
    "PRIME MINISTER’S INSTRUCTIONS": "instructions",
    "PRIME MINISTER’S INSTRUCTION": "instructions",
    "INSTRUCTIONS DU PREMIER MINISTRE": "instructions",
    "INSTRUCTION DU PREMIER MINISTRE": "instructions",
    # French instructions named by who gives them between the kind and the number (2026-11-16: not
    # recognised, so the French version was found only by its pages, and ran on into the next one).
    "INSTRUCTIONS MINISTÉRIELLES": "instructions",
    "INSTRUCTION MINISTÉRIELLE": "instructions",
    "INSTRUCTIONS DU MINISTRE": "instructions",
    "INSTRUCTION DU MINISTRE": "instructions",
    "INSTRUCTIONS DU REGISTRAIRE GÉNÉRAL": "instructions",
    "INSTRUCTIONS DU REGISTRAIRE GENERAL": "instructions",
    "INSTRUCTION DU REGISTRAIRE GÉNÉRAL": "instructions",
    "INSTRUCTION DU REGISTRAIRE GENERAL": "instructions",
    "INSTRUCTIONS DE L’AUDITEUR GÉNÉRAL": "instructions",
    "INSTRUCTIONS DE L’AUDITEUR GENERAL": "instructions",
    "INSTRUCTION DE L’AUDITEUR GÉNÉRAL": "instructions",
    "INSTRUCTION DE L’AUDITEUR GENERAL": "instructions",
    "AMABWIRIZA YA PEREZIDA W’URUKIKO RW’IKIRENGA": "practice_direction",
    "AMABWIRIZA YA MINISITIRI": "instructions",
    "MINISTERIAL INSTRUCTIONS": "instructions",
    "MINISTERIAL INSTRUCTION": "instructions",
    "PRACTICE DIRECTIONS OF THE PRESIDENT OF THE SUPREME COURT": "practice_direction",
    "PRACTICE DIRECTION OF THE PRESIDENT OF THE SUPREME COURT": "practice_direction",
    "PRACTICE DIRECTIONS": "practice_direction",
    "PRACTICE DIRECTION": "practice_direction",
    "INSTRUCTIONS DU PRÉSIDENT DE LA COUR SUPRÊME": "practice_direction",
    "INSTRUCTION DU PRÉSIDENT DE LA COUR SUPRÊME": "practice_direction",
    "DIRECTIVES PRATIQUES": "practice_direction",
    "DIRECTIVE PRATIQUE": "practice_direction",
    "REGULATION": "regulations",
    "REGULATIONS": "regulations",
    "CAPITAL MARKET REGULATION": "regulations",
    "CAPITAL MARKET REGULATIONS": "regulations",
    "CAPITAL MARKETS REGULATION": "regulations",
    "CAPITAL MARKETS REGULATIONS": "regulations",
    # The Capital Market Authority's French names its regulations "DIRECTIVES" (a practice direction
    # is "DIRECTIVES PRATIQUES", and another language's kind wins over regulations).
    "DIRECTIVE": "regulations",
    "DIRECTIVES": "regulations",
    # Its guidelines: "GUIDELINES N° 002/CMA_G/2023", "IMIRONGO NGENDERWAHO N° 002/CMA_G/2023".
    "GUIDELINES": "regulations",
    # The Rwanda Revenue Authority's: "COMMISSIONER GENERAL RULES Nº 004/2020", "COMMISSIONER GENERAL DIRECTIVES Nº
    # 003/2020", in French "DIRECTIVES DU COMMISSAIRE GENERAL" (2026-11-19: neither opened where its heading went on
    # over two lines, so the English and French of n° 003/2020 held n° 004 and n° 005 too).
    "COMMISSIONER GENERAL RULES": "regulations",
    "COMMISSIONER GENERAL DIRECTIVE": "regulations",
    "COMMISSIONER GENERAL DIRECTIVES": "regulations",
    "IMIRONGO NGENDERWAHO": "regulations",
    "RÈGLEMENT": "regulations",
    "RÈGLEMENTS": "regulations",
    "INSTRUCTION": "instructions",
    "INSTRUCTIONS": "instructions",
    # Older kinds (before 1994 and in RLRC's repealed laws).
    "ITEGEKO-TEKA": "decree_law",
    "DECREE-LAW": "decree_law",
    "DÉCRET-LOI": "decree_law",
    "ORDONNANCE-LOI": "ordinance",
    "ORDONNANCE LÉGISLATIVE": "ordinance",
    "ORDONNANCE": "ordinance",
    "ORDINANCE": "ordinance",
    "DÉCRET": "decree",
    "DECREE": "decree",
    "ARRÊTÉ ROYAL": "royal_decree",
    "ITEKA RYA MINISTRI": "ministerial_order",
}
# A date in figures: "12/03/1999", and on older pages "14-3-1974" or "1.3.1964".
DATE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-]((?:19|20)\d\d)\b")
CONTENTS = re.compile(r"^(ISHAKIRO|TABLE OF CONTENTS|TABLE DES MATI[ÈE]RES)\b", re.I)
# Where the body begins: a law's "We, KAGAME Paul," or an order's own author ("The Minister of …;",
# "Minisitiri w'…;", "Le Ministre …;"), when an order has no contents list printed again after it.
PREAMBLE = re.compile(
    r"^(Twebwe|We|Nous)\s*,\s|^(The\s+(Prime\s+)?Minister|Minisitiri|Le\s+(Premier\s+)?Ministre|La\s+Ministre)\b.{0,120}[;,]$"
    # A treaty (RLRC's international instruments) heads its preamble.
    r"|^(PR[ÉE]AMBULE|PREAMBLE|IRANGASHINGIRO)\s*:?$",
    re.I,
)
# Surer signs that a range holds an instrument's body, not only its title over a contents list: its
# enacting words ("HEREBY ORDERS:", "ATEGETSE:", "ARRÊTE :") and its signature's place and date
# ("Kigali, on 22/03/2016"). PREAMBLE alone missed "The Prime Minister," ended by a comma (2026-10-29).
BODY = re.compile(
    r"^(?:HEREBY\s+)?(?:ORDERS|ADOPTS|ENACTS|DECREES|PROMULGATES|DETERMINES)\s*:\s*$"
    r"|^(?:ATEGETSE|YEMEJE|ITANGAJE|ARR[ÊE]T[EÉ]|ADOPTE|D[ÉE]CR[ÈE]TE|PROMULGUE)\s*:\s*$"
    r"|^(?:Kigali|Bikorewe\s+i\s+Kigali|Fait\s+[àa]\s+Kigali|Done\s+(?:in|at)\s+Kigali)\s*,?\s+(?:on|ku\s?wa|le)\b",
    re.I,
)
# A capitals line ending in these words goes on over the next: "AMENDING MINISTERIAL / INSTRUCTIONS N°
# 612/08.11 OF …", "PORTANT MODIFICATION DES / INSTRUCTIONS MINISTÉRIELLES N° …". What the next line
# names is the instrument this title amends or cites, not one beginning there.
TITLE_GOES_ON = re.compile(
    r"(?:\b(?:OF|THE|TO|AND|DES|DU|DE|ET|LA|LES)"
    # an amending word, and the first words of the kind it names ("AMENDING MINISTERIAL")
    r"|\b(?:AMENDING|MODIFYING|REPEALING|COMPLEMENTING|SUPPLEMENTING|REPLACING"
    r"|MODIFIANT|COMPL[ÉE]TANT|ABROGEANT|REMPLA[ÇC]ANT"
    r"|AHINDURA|RIHINDURA|AYUZUZA|RYUZUZA|AVANAHO|RIVANAHO|ASIMBURA|RISIMBURA)(?:\s+[^\s\d]+){0,2})\s*$"
)
# The same, on a letter-spaced line read with its spaces taken out ("CO MP LE ME NTING O RG ANIC").
AMENDS_SPACED = re.compile(
    r"(?:AMENDING|MODIFYING|REPEALING|COMPLEMENTING|SUPPLEMENTING|REPLACING"
    r"|MODIFIANT|COMPL[ÉE]TANT|ABROGEANT|REMPLA[ÇC]ANT"
    r"|AHINDURA|RIHINDURA|AYUZUZA|RYUZUZA|AVANAHO|RIVANAHO|ASIMBURA|RISIMBURA)[^\W\d]{0,12}$"
)
# An amendment of the Constitution is read from the Constitution's heading under it ("AMENDMENT N° 04
# OF 17/06/2010 OF / THE CONSTITUTION OF THE REPUBLIC …"), so that heading begins it all the same.
CONSTITUTION_AMENDED = re.compile(r"^(?:AMENDMENT|R[ÉE]VISION|IVUGURURW?A)\b")
# A title never runs on to another page, nor past this length (the longest printed is about 300
# characters): beyond either, the body has begun even where nothing above recognised its start.
HEADING_MAX = 600

# Structure, in each language. "mbere", "One" and "premier" are the first of each.
ONE = r"(?i:mbere|one|premi(?:er|ère)|first)"
# Treaties number their articles in Roman numerals: "Article I", "Article XIV" (never empty).
ROMAN = r"(?=[IVXL])(?:XL|L?X{0,3})(?:IX|IV|V?I{0,3})(?![A-Za-z])"
# An article heading: the number, then a colon (or full stop), a capitalised title or nothing;
# "Article 119 of this Law" at the start of a wrapped line is a reference, not a heading. The
# Gazette's own slips are accepted and flagged for the reviewer: "Ingingoya 2", "ngingo ya 119",
# "Ingingo 152", "Article167", and "Article 20" printed in the Kinyarwanda column.
_TAIL = r"\s*(?:[:.]\s*(.*)|\s+([A-ZÀ-Ý].*)|$)"
ARTICLE = {
    "rw": re.compile(rf"^(?:[Ii]?ngingo\s*(?:ya\s*)?|INGINGO\s+YA\s+|Article\s*)({ONE}|\d+|{ROMAN}){_TAIL}"),
    # Older pages abbreviate it: "Art. 2.", "Art. 1er." (the 1970s Gazette), "ART. 2." (Organic Law 1/1985).
    "en": re.compile(rf"^(?:Article|ARTICLE|Art\.|ART\.)\s*({ONE}|\d+|{ROMAN}){_TAIL}"),
    "fr": re.compile(rf"^(?:Article|ARTICLE|Art\.|ART\.)\s*({ONE}|\d+|{ROMAN})(?:er|ère)?{_TAIL}"),
}
STANDARD_ARTICLE = {
    "rw": re.compile(rf"^Ingingo ya ({ONE}|\d+|{ROMAN})\s?:"),
    "en": re.compile(rf"^Article ({ONE}|\d+|{ROMAN})\s?:"),
    "fr": re.compile(rf"^Article ({ONE}|\d+|{ROMAN})\s?:"),
}
LANGUAGE_NAMES = {"rw": "Kinyarwanda", "en": "English", "fr": "French"}
DIVISIONS = {
    "rw": [
        ("title", re.compile(r"^INTERURO\s+YA\s+(\S+)\s*[:.]?\s*(.*)$")),
        ("chapter", re.compile(r"^UMUTWE\s+WA\s+(\S+)\s*[:.]?\s*(.*)$")),
        ("section", re.compile(r"^Icyiciro\s+cya\s+(\S+)\s*[:.]?\s*(.*)$", re.I)),
        ("subsection", re.compile(r"^Akiciro\s+ka\s+(\S+)\s*[:.]?\s*(.*)$", re.I)),
    ],
    "en": [
        ("title", re.compile(r"^TITLE\s+(\S+)\s*[:.]?\s*(.*)$")),
        ("chapter", re.compile(r"^CHAPTER\s+(\S+)\s*[:.]?\s*(.*)$")),
        ("section", re.compile(r"^Section\s+(\S+)\s*[:.]?\s*(.*)$", re.I)),
        ("subsection", re.compile(r"^Sub-?section\s+(\S+)\s*[:.]?\s*(.*)$", re.I)),
    ],
    "fr": [
        ("title", re.compile(r"^TITRE\s+(\S+)\s*[:.]?\s*(.*)$")),
        ("chapter", re.compile(r"^CHAPITRE\s+(\S+)\s*[:.]?\s*(.*)$")),
        ("section", re.compile(r"^Section\s+(\S+)\s*[:.]?\s*(.*)$", re.I)),
        ("subsection", re.compile(r"^Sous-section\s+(\S+)\s*[:.]?\s*(.*)$", re.I)),
    ],
}


# --- lines and columns ------------------------------------------------------------------------------


# A raised "º" set as its own small word: "Loi n o 71/2024" is "Loi nº 71/2024".
RAISED_O = re.compile(r"\b([Nn]) o (?=\d)")


def lines_of(words: list[dict]) -> list[dict]:
    """Words grouped into printed lines by their vertical centre, each line read left to right.
    (Underlined or bold labels sit a little off the baseline; grouping by top edge splits them.)"""
    if not words:
        return []
    height = statistics.median(w["ymax"] - w["ymin"] for w in words) or 1.0
    ordered = sorted(words, key=lambda w: (w["ymin"] + w["ymax"]) / 2)
    lines: list[list[dict]] = []
    for word in ordered:
        centre = (word["ymin"] + word["ymax"]) / 2
        if lines:
            last = lines[-1]
            last_centre = statistics.mean((w["ymin"] + w["ymax"]) / 2 for w in last)
            if abs(centre - last_centre) <= 0.45 * height:
                last.append(word)
                continue
        lines.append([word])
    out = []
    for line in lines:
        line.sort(key=lambda w: w["xmin"])
        out.append(
            {
                "text": RAISED_O.sub(r"\1º ", " ".join(w["text"] for w in line)),
                "x0": round(min(w["xmin"] for w in line), 1),
                "y0": round(min(w["ymin"] for w in line), 1),
                "x1": round(max(w["xmax"] for w in line), 1),
                "y1": round(max(w["ymax"] for w in line), 1),
            }
        )
        if any("confidence" in w for w in line):
            # Read by our OCR: the words it was unsure of, which a second reading may replace.
            out[-1]["doubtful"] = [w["text"] for w in line if doubtful(w)]
    return out


# A word our OCR read with little confidence, or that no Rwandan text spells: letters of another
# script, a dotless ı, a full stop inside a lower-case word ("kwisuzum.sha" for broken type).
STRANGE = re.compile(r"[^\x00-\x7f\u00c0-\u024f\u2018-\u201f«»°º–—…§€]|ı|[a-zà-ÿ]\.[a-zà-ÿ]{2,}")
SURE = 0.9


def doubtful(word: dict) -> bool:
    return word.get("confidence", 1.0) < SURE or bool(STRANGE.search(word["text"]))


def held_gutters(words: list[dict], spans: list[tuple[float, float]]) -> bool:
    """Whether another page's columns hold on this one: words on each side of every gutter, and few
    crossing it (a centred date or signature)."""
    if len(spans) < 2 or not words:
        return False
    for (_, end), (start, _) in pairwise(spans):
        gutter = (end + start) / 2
        crossing = sum(1 for w in words if w["xmin"] < gutter < w["xmax"])
        left = sum(1 for w in words if (w["xmin"] + w["xmax"]) / 2 < gutter)
        if crossing > max(3, 0.08 * len(words)) or min(left, len(words) - left) < 3:
            return False
    return True


def lopsided(words: list[dict], spans: list[tuple[float, float]]) -> bool:
    """Whether a page's own columns leave one nearly empty (under 15% of its words; a language column
    holds nearer half): the measure put a gutter where there is none, as a signature centred across
    the real one can make it do."""
    if len(spans) < 2 or not words:
        return False
    counts = [0] * len(spans)
    for w in words:
        centre = (w["xmin"] + w["xmax"]) / 2
        counts[
            min(
                range(len(spans)),
                key=lambda i: (
                    0
                    if spans[i][0] <= centre < spans[i][1]
                    else min(abs(centre - spans[i][0]), abs(centre - spans[i][1]))
                ),
            )
        ] += 1
    return min(counts) < 0.15 * len(words)


def split_page(
    page: dict,
    number: int,
    carried: str | None = None,
    tables: list[dict] | None = None,
    spans: list[tuple[float, float]] | None = None,
) -> dict:
    """A page's columns, each with its language and lines; running headers set apart as furniture.
    `spans` gives the columns instead of measuring them (split_issue: the page before's)."""
    # Columns are measured without the tables' words: a table's amount columns are not languages.
    in_tables = {id(w) for table in tables or [] for w in table["words"]}
    all_tables = False
    if spans is None:
        spans = gazette_layout.columns(
            {**page, "words": [w for w in page["words"] if id(w) not in in_tables]}
        )
        if not spans and in_tables:
            # Tables hold the whole page: it is one column, as wide as its words. Before 2026-12-17 such a
            # page had no column, so its tables had nowhere to stand and no document held a word of it.
            spans = [(min(w["xmin"] for w in page["words"]), max(w["xmax"] for w in page["words"]))]
            all_tables = True
    furniture, columns = [], []
    three = len(spans) == 3
    # Each word to the column it lies in, or the nearest: a word alone at a column's edge (an
    # "Article" set a little apart) can fall in what the measure took for the gutter.
    by_column: list[list[dict]] = [[] for _ in spans]
    for word in page["words"]:
        if id(word) in in_tables:
            continue
        centre = (word["xmin"] + word["xmax"]) / 2
        if spans:
            distance = [0 if a <= centre < b else min(abs(centre - a), abs(centre - b)) for a, b in spans]
            by_column[distance.index(min(distance))].append(word)

    def nearest(centre: float) -> int:
        distance = [0 if a <= centre < b else min(abs(centre - a), abs(centre - b)) for a, b in spans]
        return distance.index(min(distance))

    home = (
        {id(table): nearest((table["box"][0] + table["box"][2]) / 2) for table in tables or []}
        if spans
        else {}
    )
    for index, ((x0, x1), inside) in enumerate(zip(spans, by_column, strict=True)):
        kept = []
        for position, line in enumerate(lines_of(inside)):
            # Running headers sit in the top tenth (or open the column, on pages with a deeper top
            # margin); page numbers lower than one might think (about 0.9).
            edge = position < 2 or line["y0"] < 0.09 * page["height"] or line["y1"] > 0.85 * page["height"]
            if edge and FURNITURE.match(line["text"].strip()):
                furniture.append(line)
            else:
                kept.append(line)
        for table in tables or []:
            tx0, ty0, tx1, ty1 = table["box"]
            if home.get(id(table)) == index:
                kept.append(
                    {
                        "text": "",
                        "table": {k: table[k] for k in ("header_rows", "body_rows")},
                        "x0": round(tx0, 1),
                        "y0": round(ty0, 1),
                        "x1": round(tx1, 1),
                        "y1": round(ty1, 1),
                    }
                )
        kept.sort(key=lambda line: line["y0"])
        # A column's language from all its words, its tables' included: a page of figures with a
        # line or two of text is still in the language of its headings and item names.
        language, marks = gazette_layout.language(
            [line["text"] for line in kept]
            + [
                cell["text"]
                for line in kept
                if line.get("table")
                for row in line["table"]["body_rows"]
                for cell in row
            ]
            + [
                cell["text"]
                for line in kept
                if line.get("table")
                for row in line["table"]["header_rows"]
                for cell in row
            ]
        )
        if all_tables and marks.get(carried) and marks.get(language, 0) < 2 * marks[carried]:
            # Names and headings printed in two languages in a table's cells: the table goes on in the text's
            # language (Law 15/2009's budget, page 337: 25 Kinyarwanda marks to 24 English, inside the English).
            language = carried
        columns.append(
            {"language": language or carried, "x0": round(x0, 1), "x1": round(x1, 1), "lines": kept}
        )
    # Every three-column page measured prints Kinyarwanda, English and French in that order; three
    # columns whose words say otherwise (a table in one language) are not taken for the three.
    detected = [c["language"] for c in columns]
    parallel = three and all(d in (None, expected) for d, expected in zip(detected, LANGUAGES, strict=True))
    parallel = parallel and any(d == expected for d, expected in zip(detected, LANGUAGES, strict=True))
    for column, expected in zip(columns, LANGUAGES, strict=False):
        if parallel:
            column["language"] = expected
    return {
        "page": number,
        "width": page["width"],
        "height": page["height"],
        "layout": "parallel" if parallel else ("single" if len(spans) == 1 else f"{len(spans)}_columns"),
        "columns": columns,
        "furniture": furniture,
    }


def _gutter_offset(own: list[tuple[float, float]], spans: list[tuple[float, float]]) -> float:
    """How far a page's own measured gutters lie from the nearest of another page's (none: a page read as one
    column measured none)."""
    theirs = [(a[1] + b[0]) / 2 for a, b in pairwise(spans)]
    return max((min(abs((a[1] + b[0]) / 2 - t) for t in theirs) for a, b in pairwise(own)), default=0.0)


def _fewer_columns(
    pages: list[dict], out: list[dict], tables: dict[int, list[dict]], carried_at: list[str | None]
) -> None:
    """Pages measured with fewer columns than the three languages around them, read by those languages'
    columns: a narrow gutter not measured read English and French as one French column (Gazette n° special
    of 20/05/2010, pages 25-26: the English body of Presidential Order 06/01 reached no document), or the
    three as one (Prime Minister's Order 028/03 of 2018, page 99). Not a front page (cover_page). A page
    takes the columns of the nearest pages, before or after, that print the three languages side by side,
    whose gutter lies where the page's own measured one does (within 18 pt), whose gutters hold on it,
    and each of whose columns reads as its own language there."""
    threes = [
        (k, [(c["x0"], c["x1"]) for c in split["columns"]])
        for k, split in enumerate(out)
        if split["layout"] == "parallel" and [c["language"] for c in split["columns"]] == list(LANGUAGES)
    ]
    for k, split in enumerate(out):
        own = [(c["x0"], c["x1"]) for c in split["columns"]]
        if not threes or split["layout"] == "cover" or not own or len(own) >= len(LANGUAGES):
            continue
        found = tables.get(k + 1)
        in_tables = {id(w) for table in found or [] for w in table["words"]}
        words = [w for w in pages[k]["words"] if id(w) not in in_tables]
        near = sorted(threes, key=lambda item: abs(item[0] - k))[:6]
        for _, spans in sorted(near, key=lambda item: _gutter_offset(own, item[1])):
            if _gutter_offset(own, spans) > 18 or not held_gutters(words, spans):
                continue
            kept = split_page(pages[k], k + 1, carried_at[k], found, spans=spans)
            if all(
                gazette_layout.language([line["text"] for line in c["lines"]])[0] == expected
                for c, expected in zip(kept["columns"], LANGUAGES, strict=True)
            ):
                out[k] = kept
                break


def side_by_side(split: dict) -> bool:
    """Whether a page prints different languages side by side: two or more columns, each of a language
    and none the same, about as wide as each other (a table's columns are neither)."""
    sides = [c["language"] for c in split["columns"]]
    widths = [c["x1"] - c["x0"] for c in split["columns"]]
    return (
        len(sides) > 1
        and None not in sides
        and len(set(sides)) == len(sides)
        and max(widths) <= 1.5 * min(widths)
    )


def fitted_gutters(
    words: list[dict], spans: list[tuple[float, float]], reach: float = 60
) -> list[tuple[float, float]]:
    """Another page's columns moved to where this page's own gutters lie: each gutter goes to the middle
    of the widest stretch, within `reach` points of it, that the fewest of this page's words cross. A
    facing page's margins differ (2026-12-11 review): on rw-constitution-1973 page 16 the borrowed gutter
    lay some 45 pt from the page's own, and the first Kinyarwanda word of each line was read as French.
    (Searched over the middle third of the page, it found blank patches inside a column.)"""
    if len(spans) < 2 or not words:
        return spans
    edges = [list(span) for span in spans]
    for i, ((_, end), (start, _)) in enumerate(pairwise(spans)):
        gutter = (end + start) / 2
        xs = [gutter + step for step in range(-int(reach), int(reach) + 1)]
        crossing = [sum(1 for w in words if w["xmin"] < x < w["xmax"]) for x in xs]
        fewest = min(crossing)
        # Stretches of x each crossed by the fewest words; the widest is the gutter (ties: the nearest).
        runs, run = [], []
        for x, n in zip(xs, crossing, strict=True):
            if n == fewest:
                run.append(x)
            elif run:
                runs.append(run)
                run = []
        if run:
            runs.append(run)
        best = max(runs, key=lambda r: (r[-1] - r[0], -abs((r[0] + r[-1]) / 2 - gutter)))
        middle = (best[0] + best[-1]) / 2
        edges[i][1] = min(edges[i][1] + middle - gutter, middle)
        edges[i + 1][0] = max(edges[i + 1][0] + middle - gutter, middle)
    return [(a, b) for a, b in edges]


def _own_gutter(words: list[dict], height: float):
    """A page's own gutter between two columns, where its text says so plainly: the x, in the middle half
    of its words, over which the most of its rows of three words or more have their widest gap, less one
    for each of their words crossing it; with that score, and the scoring itself (to compare another
    gutter). None where the score is under two in five of those rows (a skewed scan joins some rows
    across the gutter: rw-law-1963-935d63c9 page 22): on a list of names the widest gaps fall anywhere.
    Rows of a word or two are left out: the names and "(sé)" centred across a law's last page. A
    borrowed gutter fitted within 60 pt missed gutters lying further off (2026-12-12 review:
    rw-law-1963-ac8d1f43 page 8, some 135 pt, 95 words on the wrong side; every page this moves on the
    141 fr/rw sample checked on its scan); a plain search for the emptiest stretch found blank patches
    inside a column."""
    rows = [
        row for row in _rows([w for w in words if 0.1 * height < w["ymin"] < 0.9 * height]) if len(row) >= 3
    ]
    body = [w for row in rows for w in row]
    gaps = [
        (a["xmax"], b["xmin"])
        for a, b in (max(pairwise(row), key=lambda ab: ab[1]["xmin"] - ab[0]["xmax"]) for row in rows)
    ]
    if not gaps:
        return None

    def score(x: float) -> int:
        return sum(1 for a, b in gaps if a <= x <= b) - sum(1 for w in body if w["xmin"] < x < w["xmax"])

    left, right = min(w["xmin"] for w in body), max(w["xmax"] for w in body)
    first, last = int(left + 0.25 * (right - left)), int(left + 0.75 * (right - left))
    xs = list(range(first, last + 1))
    # Each x's score by running sums: +1 over each widest gap, -1 over each word's inside.
    steps = [0] * (len(xs) + 1)
    for lo, hi, weight in [(math.ceil(a), math.floor(b), 1) for a, b in gaps] + [
        (math.floor(w["xmin"]) + 1, math.ceil(w["xmax"]) - 1, -1) for w in body
    ]:
        lo, hi = max(lo, first), min(hi, last)
        if lo <= hi:
            steps[lo - first] += weight
            steps[hi - first + 1] -= weight
    scores = list(accumulate(steps[:-1]))
    best = max(scores, default=0)
    if best < 0.4 * len(rows):
        return None
    runs, run = [], []
    for x, n in zip(xs, scores, strict=True):
        if n == best and (not run or x == run[-1] + 1):
            run.append(x)
        elif n == best:
            runs.append(run)
            run = [x]
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    middle = max(runs, key=len)
    return (middle[0] + middle[-1]) / 2, best, score


def _two_languages(
    pages: list[dict], out: list[dict], tables: dict[int, list[dict]], carried_at: list[str | None]
) -> None:
    """Pages read as one column in a file that prints two languages side by side, read by those
    languages' columns (_fewer_columns does so for the three of the Gazette since about 2008). Before
    then the Gazette printed French and Kinyarwanda only; a page whose gutter a line crosses (the
    signatures centred across a law's last page, its title across its first) was read as one French
    column and its Kinyarwanda reached no document (2026-12-11: rw-law-1966-e0397c page 13, the
    decree-law 20/75 page 13, Law 18/1982 pages 1 and 4; 140 pages of 104 files). A page takes the
    columns of the nearest such page, before or after, whose gutters hold on it, when each of its
    columns then reads as that column's language: a page printed in one language never does."""
    pairs = [
        (k, [(c["x0"], c["x1"]) for c in split["columns"]], [c["language"] for c in split["columns"]])
        for k, split in enumerate(out)
        if split["layout"] != "parallel" and side_by_side(split)
    ]
    for k, split in enumerate(out):
        if not pairs or split["layout"] != "single":
            continue
        found = tables.get(k + 1)
        in_tables = {id(w) for table in found or [] for w in table["words"]}
        words = [w for w in pages[k]["words"] if id(w) not in in_tables]
        own = _own_gutter(words, pages[k]["height"])
        for _, theirs, languages in sorted(pairs, key=lambda item: abs(item[0] - k))[:6]:
            fitted = fitted_gutters(words, theirs)
            tried = [fitted]
            # The page's own gutter first, where it is plainer than the fitted one; else the fitted one.
            if own and len(fitted) == 2 and own[1] > own[2]((fitted[0][1] + fitted[1][0]) / 2):
                shift = own[0] - (fitted[0][1] + fitted[1][0]) / 2
                tried.insert(
                    0,
                    # The page's print lies that much off its neighbour's: its outer edges too (a column
                    # half as wide again as the other is not read as a language of its own, side_by_side).
                    [
                        (max(fitted[0][0] + shift, 0), min(fitted[0][1] + shift, own[0])),
                        (max(fitted[1][0] + shift, own[0]), min(fitted[1][1] + shift, pages[k]["width"])),
                    ],
                )
            kept = None
            for spans in tried:
                if not held_gutters(words, spans):
                    continue
                split_here = _whole_lines_across(pages[k], k + 1, carried_at[k], found, spans, languages)
                if [
                    gazette_layout.language([line["text"] for line in c["lines"]])[0]
                    for c in split_here["columns"]
                ] == languages:
                    kept = split_here
                    break
            if kept:
                for column, language in zip(kept["columns"], languages, strict=True):
                    column["language"] = language
                out[k] = kept
                break


def _whole_lines_across(
    page: dict,
    number: int,
    carried: str | None,
    tables: list[dict] | None,
    spans: list[tuple[float, float]],
    languages: list[str],
) -> dict:
    """A page split by `spans`, each line in large type printed across a gutter (a cover's title) kept
    whole: given to the column of its own language (line_language), or to every column where its
    language cannot be told. Cut at the
    gutter, a cover's French and Kinyarwanda titles read "CONSTITUTION la RWANDAISE NSHINGA…"
    (rw-constitution-1962-82af45 page 2; 2026-12-11 review). A line across is one in type at least 1.6 times
    the page's, with a word printed over a gutter or a gap over it no wider than its other spaces (and
    than its words are tall). Kept whole wherever they crossed, signatures and skewed lines put words of
    one language in the other's column on three-language issues (2026-12-11)."""
    gutters = [(a[1] + b[0]) / 2 for a, b in pairwise(spans)]
    in_tables = {id(w) for table in tables or [] for w in table["words"]}
    words = [w for w in page["words"] if id(w) not in in_tables]
    text_height = statistics.median(w["ymax"] - w["ymin"] for w in words) if words else 1.0
    across = []
    for row in _rows(words):
        height = statistics.median(w["ymax"] - w["ymin"] for w in row) or 1.0
        if height < 1.6 * text_height:
            continue  # only a title in large type: a signature or a skewed line is left as it was split
        # Two titles printed side by side, one in each column's language, are two lines (2026-12-12 review:
        # decree-law 39/75's Kinyarwanda title, kept whole with the French, reached only the French text).
        halves = [
            " ".join(w["text"] for w in row if ((w["xmin"] + w["xmax"]) / 2 < gutters[0]) == left)
            for left in (True, False)
        ]
        sides = [line_language(half) for half in halves if half]
        if len(sides) == 2 and None not in sides and sides[0] != sides[1]:
            continue
        if any(w["xmin"] < g < w["xmax"] for w in row for g in gutters):
            across.append(row)  # a word printed over the gutter
            continue
        gaps = [
            (b["xmin"] - a["xmax"], a["xmax"] <= g <= b["xmin"]) for a, b in pairwise(row) for g in gutters
        ]
        at = [gap for gap, over in gaps if over]
        spaces = [gap for gap, over in gaps if not over]
        # The gap over the gutter no wider than a space between the row's words (or, in a row of two
        # words, than the words are tall): a title in large type, not two columns' lines side by side.
        if at and at[0] < height and (not spaces or at[0] <= 2 * statistics.median(spaces)):
            across.append(row)
    if not across:
        return split_page(page, number, carried, tables, spans=spans)
    ids = {id(w) for row in across for w in row}
    split = split_page(
        {**page, "words": [w for w in page["words"] if id(w) not in ids]},
        number,
        carried,
        tables,
        spans=spans,
    )
    for row in across:
        whole = _line(row, across=True)
        edge = whole["y0"] < 0.09 * page["height"] or whole["y1"] > 0.85 * page["height"]
        if edge and FURNITURE.match(whole["text"].strip()):
            split["furniture"].append(whole)
            continue
        language = line_language(whole["text"])
        for i, column in enumerate(split["columns"]):
            if language not in languages or languages[i] == language:
                column["lines"] = sorted([*column["lines"], whole], key=lambda line: line["y0"])
    return split


def split_issue(pages: list[dict], tables: dict[int, list[dict]] | None = None) -> list[dict]:
    """Every page split; `tables` are the ruled tables found on each page (ruled_tables), whose
    words then come out as tables and not as lines of text. A page keeps its own columns unless they
    leave one nearly empty while the page before's languages side by side hold on it and read there
    as the same languages, in the same order (rw-decree-law-20-76, page 2: a signature centred across
    the gutter moved the measured gutter to the margin and read the Kinyarwanda into the French).
    Pipelines .1 to .3 took an earlier page's columns whenever they held, and lost 3,588 orders."""
    out, carried, previous = [], None, None
    carried_at: list[str | None] = []  # the language carried into each page
    for number, page in enumerate(pages, 1):
        found = (tables or {}).get(number)
        carried_at.append(carried)
        split = split_page(page, number, carried, found)
        if previous:
            in_tables = {id(w) for table in found or [] for w in table["words"]}
            words = [w for w in page["words"] if id(w) not in in_tables]
            own = [(c["x0"], c["x1"]) for c in split["columns"]]
            if len(own) == len(previous[0]) and lopsided(words, own) and held_gutters(words, previous[0]):
                kept = split_page(page, number, carried, found, spans=previous[0])
                if [c["language"] for c in kept["columns"]] == previous[1]:
                    split = kept
        languages = [c["language"] for c in split["columns"] if c["language"]]
        carried = languages[-1] if languages else carried
        # The page's columns, for the next page, when they are languages side by side.
        sides = [c["language"] for c in split["columns"]]
        previous = ([(c["x0"], c["x1"]) for c in split["columns"]], sides) if side_by_side(split) else None
        out.append(split)
    # A page read as one column of no language whose next page prints the three languages side by side
    # (an RLRC file's cover, a Gazette's front page): its title lines run across the page, so no gutter
    # was measured. It is read again by the next page's columns, each line across them kept whole in
    # its own language (before 2026-10-29 such a page reached no document).
    for k, split in enumerate(out):
        nxt = out[k + 1] if k + 1 < len(out) else None
        if (
            nxt is not None
            and split["layout"] == "single"
            and all(c["language"] is None for c in split["columns"])
            and nxt["layout"] == "parallel"
            and not (tables or {}).get(split["page"])
        ):
            out[k] = cover_page(pages[k], split, [(c["x0"], c["x1"]) for c in nxt["columns"]])
    _fewer_columns(pages, out, tables or {}, carried_at)
    _two_languages(pages, out, tables or {}, carried_at)
    return out


# A title's last words that a year goes on from ("… IMARI YA LETA Y'UMWAKA WA" / "2006").
YEAR_GOES_ON = re.compile(r"(?i)\b(?:umwaka\s+wa|(?:fiscal\s+|financial\s+)?year|ann[ée]e|exercice)\s*$")
YEAR_ALONE = re.compile(r"^(?:19|20)\d{2}\s*[.;]?$")


def _year_of_title(title: str, line: str) -> bool:
    return bool(YEAR_ALONE.match(line.strip()) and YEAR_GOES_ON.search(title.strip()))


def _title_begins(texts: list[str], language: str) -> bool:
    """Whether the first of these lines opens an instrument in this language, alone or with the next two."""
    joined = (" ".join(texts[: n + 1]).translate(_HEADING_APOSTROPHE) for n in range(min(3, len(texts))))
    return any(OPENING[language].match(text) or CONSTITUTION[language].match(text) for text in joined)


def title_at_foot(split: list[dict]) -> list[dict]:
    """An instrument's title printed at the foot of a page of another language, or of none (a front page with
    the contents in every language), while its text begins on the next page: the title and what follows it on
    the page become a column of the instrument's own language. The languages of some issues are printed one after
    the other, so nothing beside such a title tells its language, and before 2026-12-27 the instrument opened
    nowhere: its whole text in that language was in no document.

    Only where the next page is one column of that language, goes on with a body or contents and opens no
    instrument itself, no other page prints that number as a title in that language, and nothing under the title
    is a contents line or in another language. Anything less sure stays reported (accounting.rwanda_issue)."""
    out = list(split)
    for k, page in enumerate(split[:-1]):
        after = split[k + 1]
        if [len(p["columns"]) for p in (page, after)] != [1, 1]:
            continue
        column, language = page["columns"][0], after["columns"][0]["language"]
        if language not in LANGUAGES or column["language"] == language or after["page"] != page["page"] + 1:
            continue
        lines = column["lines"]
        texts = [line["text"].strip() for line in lines]
        at = max((i for i in range(len(lines)) if _title_begins(texts[i:], language)), default=None)
        if at is None or any(
            line.get("table") or LEADERS_TO_PAGE.search(text) or line_language(text) not in (None, language)
            for line, text in zip(lines[at:], texts[at:], strict=True)
        ):
            continue
        following = [line["text"].strip() for line in after["columns"][0]["lines"]]
        if any(_title_begins(following[i:], language) for i in range(min(5, len(following)))) or not any(
            PREAMBLE.match(text) or BODY.match(text) or CONTENTS.match(text) for text in following
        ):
            continue
        title = [{**line, "page": page["page"]} for line in lines[at:]]
        opened = openings(title, language)
        elsewhere = openings(streams(split)[language], language)
        if len(opened) != 1 or any(numbers_agree(o["number"], opened[0]["number"]) for o in elsewhere):
            continue
        # A year alone on the title's last line was taken for the page's number.
        foot, last = [], lines[-1]
        for line in page["furniture"]:
            under = 0 < line["y0"] - last["y0"] <= 2.5 * (last["y1"] - last["y0"])
            if under and abs(line["x0"] - last["x0"]) <= 5 and _year_of_title(last["text"], line["text"]):
                foot.append(line)
        out[k] = {
            **page,
            "columns": [
                {**column, "lines": lines[:at]},
                {**column, "language": language, "lines": lines[at:] + foot},
            ],
            "furniture": [line for line in page["furniture"] if line not in foot],
        }
    return out


def flag_lost_pages(nodes: list[dict], pages: list[int], lost: dict[int, int]) -> None:
    """Tells the reviewer of a document which of its pages' words the layout lost (accounting.lost_pages:
    each page, its printed words): a page within the document's `pages`, or following on its last one, is
    flagged on the last unit printed before it."""
    if not nodes:
        return
    last = pages[1]
    while last + 1 in lost:
        last += 1
    for number in sorted(lost):
        if pages[0] <= number <= last:
            before = [node for node in nodes if node["page"] <= number]
            (before or nodes)[-1 if before else 0].setdefault("flags", []).append(
                {
                    "severity": "high",
                    "kind": "page_lost",
                    "primary": f"Page {number}: {lost[number]} printed words are in no document",
                }
            )


def _rows(words: list[dict]) -> list[list[dict]]:
    """Words in printed rows by their vertical centre (as lines_of), each row left to right."""
    if not words:
        return []
    height = statistics.median(w["ymax"] - w["ymin"] for w in words) or 1.0
    rows: list[list[dict]] = []
    for word in sorted(words, key=lambda w: (w["ymin"] + w["ymax"]) / 2):
        centre = (word["ymin"] + word["ymax"]) / 2
        if (
            rows
            and abs(centre - statistics.mean((w["ymin"] + w["ymax"]) / 2 for w in rows[-1])) <= 0.45 * height
        ):
            rows[-1].append(word)
        else:
            rows.append([word])
    return [sorted(row, key=lambda w: w["xmin"]) for row in rows]


def _line(words: list[dict], **more) -> dict:
    return {
        "text": " ".join(w["text"] for w in words),
        "x0": round(min(w["xmin"] for w in words), 1),
        "y0": round(min(w["ymin"] for w in words), 1),
        "x1": round(max(w["xmax"] for w in words), 1),
        "y1": round(max(w["ymax"] for w in words), 1),
        **more,
    }


def line_language(text: str) -> str | None:
    """A single line's language by its marker words (gazette_layout.MARKERS), where one language has
    more of them than the others; None where none or a tie."""
    counts = gazette_layout.language([text])[1]
    if not counts:
        return None
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    return ranked[0][0] if len(ranked) == 1 or ranked[0][1] > ranked[1][1] else None


def cover_page(page: dict, split: dict, spans: list[tuple[float, float]]) -> dict:
    """A cover or front page read by the next page's columns (split_issue): a row whose words cross a
    gutter is one line across the page, given to the column of its own language (line_language), or to
    every column where its language cannot be told (a date, a number); any other row's words go to the
    columns they lie in. Each line is marked "cover"; the page keeps its furniture."""
    gutters = [(spans[i][1], spans[i + 1][0]) for i in range(len(spans) - 1)]
    columns: list[list[dict]] = [[] for _ in spans]
    furniture_ids = {(line["y0"], line["text"]) for line in split["furniture"]}

    def nearest(word: dict) -> int:
        centre = (word["xmin"] + word["xmax"]) / 2
        distance = [0 if a <= centre < b else min(abs(centre - a), abs(centre - b)) for a, b in spans]
        return distance.index(min(distance))

    rows = [
        row for row in _rows(page["words"]) if (_line(row)["y0"], _line(row)["text"]) not in furniture_ids
    ]
    across = [any(w["xmin"] < g1 and w["xmax"] > g0 for w in row for g0, g1 in gutters) for row in rows]
    # A run of exactly as many lines across the page as there are languages is the title in each, printed
    # in the columns' order (Kinyarwanda, English, French), whatever their words.
    by_order: dict[int, int] = {}
    k = 0
    while k < len(rows):
        if not across[k]:
            k += 1
            continue
        run = k
        while k < len(rows) and across[k]:
            k += 1
        if k - run == len(spans):
            by_order.update({row: n for n, row in enumerate(range(run, k))})
    for k, row in enumerate(rows):
        whole = _line(row)
        if across[k]:
            language = line_language(whole["text"])
            if k in by_order:
                targets = [by_order[k]]
            elif language in LANGUAGES[: len(spans)]:
                targets = [LANGUAGES.index(language)]
            else:
                targets = range(len(spans))
            for target in targets:
                columns[target].append({**whole, "cover": True, "across": True})
            continue
        parts: dict[int, list[dict]] = {}
        for word in row:
            parts.setdefault(nearest(word), []).append(word)
        for index, words in parts.items():
            columns[index].append(_line(words, cover=True))
    return {
        **split,
        "layout": "cover",
        "columns": [
            {
                "language": LANGUAGES[i] if i < len(LANGUAGES) else None,
                "x0": round(a, 1),
                "x1": round(b, 1),
                "lines": sorted(lines, key=lambda line: line["y0"]),
            }
            for i, ((a, b), lines) in enumerate(zip(spans, columns, strict=True))
        ],
    }


# An annex opens on a page headed "UMUGEREKA W'ITEKA … / ANNEX TO … / ANNEXE À …" and closes where its
# signatories attest it: "Bibonywe kugira ngo bishyirwe ku mugereka … / Seen to be annexed to … /
# Vu pour être annexé à …". Between them it is often in one language only (an agreement, a plan,
# the budget's tables), so its pages are kept out of the instrument's language versions.
ANNEX_START = re.compile(r"^(UMUGEREKA|ANNEXE?|SCHEDULE|IMIGEREKA)\b")
# The formal title of an annex names what it is annexed to: "ANNEX II TO LAW N° …", "UMUGEREKA WA II
# W'ITEGEKO …", "ANNEXE À L'ARRÊTÉ …". A page merely headed "ANNEX II-1: …" inside an annex goes on.
ANNEX_TITLE = re.compile(
    r"^(UMUGEREKA\s+(?:WA\s+\S+\s+)?W|IMIGEREKA\s+Y|ANNEXE?S?\s+(?:[IVXLC\d]+(?:-\d+)?\s+)?(?:TO|À|A|AUX?)\b)"
)
ANNEXED = re.compile(
    r"Seen to be annexed|Bibonywe kugira ngo bishyirwe ku mugereka|Vu pour [êe]tre annex", re.I
)
ANNEX_CLOSING_SEAL = re.compile(
    r"Seal of the Republic|Ikirango cya Repubulika|Sceau de la R[ée]publique"
    r"|President of the Republic|Pr[ée]sident de la R[ée]publique|Perezida wa Repubulika"
    r"|Prime Minister|Premier Ministre|Minisitiri w['’]Intebe",
    re.I,
)


def _opens(page: dict, pattern: re.Pattern, lines: int = 2) -> bool:
    return any(pattern.match(line["text"].strip()) for c in page["columns"] for line in c["lines"][:lines])


def _page_has(page: dict, pattern: re.Pattern) -> bool:
    return any(pattern.search(line["text"]) for c in page["columns"] for line in c["lines"])


# The end of the sealing words, broken from them onto a line of its own ("Bibonywe kandi bishyizweho
# Ikirango cya" / "Repubulika:", "Seen and sealed with the Seal of the" / "Republic:").
_SEAL_TAIL = re.compile(r"(?i)^(?:of\s+the\s+)?(?:Republic|Repubulika|de\s+la\s+R[ée]publique)\s*:?$")
# A signatures page is mostly signatures: at least this share of its lines are. The rest are offices
# broken over two lines ("The Minister of Public" / "Service and Labour"), offices the signature
# patterns do not know ("Guverineri", "Umunyamabanga wa Leta …") or a running head the furniture missed.
# On the 383 issues measured on 2026-12-05 every signatures page had at least 0.5, every page of text
# after an annex without a heading at most 0.16 (a tariff, an erratum, an order whose heading prints "N˚").
_SIGNATURES_ONLY = 0.5


def _heading_anywhere(page: dict) -> bool:
    """Whether an instrument's heading is printed anywhere on the page, on one line or broken over two or
    three ("ITEKA RYA MINISITIRI W’INTEBE" / "Nº18/03 RYO KUWA 08/4/2010 …")."""
    for column in page["columns"]:
        language = column["language"]
        if language not in OPENING:
            continue
        texts = [line["text"].strip().translate(_HEADING_APOSTROPHE) for line in column["lines"]]
        for i in range(len(texts)):
            for more in (1, 2, 3):
                text = " ".join(texts[i : i + more])
                if OPENING[language].match(text) or CONSTITUTION[language].match(text):
                    return True
    return False


def signatures_page(page: dict) -> bool:
    """Whether a page holds signatures and nothing else: the date, "(sé)", the signers' names and
    offices and the sealing words, in any language, with no instrument's heading (2026-12-05: a page
    was taken for one wherever "Prime Minister" or "Minisitiri w’Intebe" was printed on it, and the
    next Prime Minister's order, whose heading is printed in those words, went into the annex before
    it)."""
    texts = [line["text"].strip() for column in page["columns"] for line in column["lines"]]
    texts = [text for text in texts if text]
    if not texts or _heading_anywhere(page) or not any(ANNEX_CLOSING_SEAL.search(t) for t in texts):
        return False
    signed = sum(
        bool(signature_line(t) or ANNEX_CLOSING_SEAL.search(t) or _SEAL_TAIL.match(t)) for t in texts
    )
    return signed >= _SIGNATURES_ONLY * len(texts)


def annex_pages(split: list[dict]) -> dict[int, int]:
    """Which pages belong to an annex: page number -> the annex's position in the issue (1, 2, …). An
    annex runs from its title to the page that says it is annexed ("Seen to be annexed …"), and takes
    the signatures page(s) printed after that (signatures_page), never a page an instrument opens on."""
    roles: dict[int, int] = {}
    count, inside, just_closed = 0, False, False
    for page in split:
        opens_annex = _opens(page, ANNEX_TITLE) or (not inside and _opens(page, ANNEX_START))
        has_annexed = _page_has(page, ANNEXED)
        opens_instrument = any(
            OPENING[c["language"]].match(line["text"].strip())
            for c in page["columns"]
            if c["language"] in OPENING
            for line in c["lines"][:2]
        )
        if opens_annex:
            count, inside, just_closed = count + 1, True, False
        elif inside and opens_instrument and not has_annexed:
            inside, just_closed = False, False  # the next instrument begins
        elif just_closed and not opens_instrument and signatures_page(page):
            # The annex's signatures, printed on a page of their own after "Seen to be annexed…" (one
            # page, or two where the signers are many): the annex's, not the instrument's.
            roles[page["page"]] = count
            continue
        else:
            just_closed = False
        if inside:
            roles[page["page"]] = count
            if has_annexed:
                inside, just_closed = False, True
    return roles


# A Gazette also prints notices that are not legislation (owner, 2026-10-29: recorded as notices, not
# prepared for review): changes of name, the statutes of associations, churches and cooperatives, the
# Rwanda Development Board's journal of companies and industrial property, reference land prices, and
# court decisions. Each by the heading that opens it, in any of the three languages.
NOTICE_HEADINGS = (
    (
        "name_change",
        re.compile(
            r"(?i)^(?:icyemezo|itangazo)?\s*(?:cyo|ryo)?\s*guhindura\s+amazina\b|change\s+of\s+names?\b|changement\s+de\s+noms?\b"
        ),
    ),
    (
        "statutes",
        re.compile(
            r"(?i)^amategeko\s*[-–]?\s*shingiro\b|^statuts\b|^statutes\b"
            r"|^(?:constitution|statuts)\s+(?:of|de|du|des)\s+(?!the\s+republic|la\s+r[ée]publique)"
        ),
    ),
    ("cooperative", re.compile(r"(?i)^(?:[a-d]\.\s*)?(?:amakoperative|cooperatives?|coop[ée]ratives?)\b")),
    (
        "companies_and_industrial_property",
        re.compile(
            r"(?i)industrial\s+property|propri[ée]t[ée]\s+industrielle|journal\s+of\s+(?:the\s+)?rdb|\brdb\s+journal"
        ),
    ),
    (
        "land_prices",
        re.compile(r"(?i)ibiciro\s+fatizo|reference\s+(?:land\s+)?prices?|prix\s+de\s+r[ée]f[ée]rence"),
    ),
    ("court_decision", re.compile(r"(?i)^urubanza\b|\bRS/INCONST\b|^(?:judgment|arr[êe]t)\s+(?:n|rs)\b")),
    # The issue's own front matter: its contents ("Ibirimo/Summary/Sommaire").
    ("front_matter", re.compile(r"(?i)^(?:ibirimo|summary|sommaire)\b")),
)
# The same, from the issue's name as the Gazette lists it ("… _Amazina + RDB_Journal").
NOTICE_ISSUE = (
    ("name_change", re.compile(r"(?i)amazina|names")),
    ("companies_and_industrial_property", re.compile(r"(?i)\brdb\b|industrial[\s_]prop|journal")),
    ("cooperative", re.compile(r"(?i)cooperative|amakoperative")),
    ("land_prices", re.compile(r"(?i)ibiciro|fatizo")),
    ("court_decision", re.compile(r"(?i)urubanza|imanza")),
    ("statutes", re.compile(r"(?i)\bfbo\b|imiryango|amatorero|abahesha")),
)


def notice_kind(text: str) -> str | None:
    for kind, pattern in NOTICE_HEADINGS:
        if pattern.search(text.strip()):
            return kind
    return None


def notices(
    issue_streams: dict[str, list[dict]],
    found: list[dict],
    issue_name: str = "",
    front_pages: set[int] | frozenset = frozenset(),
) -> list[dict]:
    """The notices of an issue (NOTICE_HEADINGS): in each language, the lines outside every instrument
    from a notice's heading to the next instrument or notice; in an issue with no instrument at all
    whose name or lines say it holds notices, all its lines. Each {kind, language, start, end, pages}."""
    out = []
    for language, lines in issue_streams.items():
        spans = sorted(
            (v["start"], v["end"])
            for entry in found
            for lang, v in entry["versions"].items()
            if lang == language
        )
        inside = [False] * len(lines)
        for start, end in spans:
            for k in range(start, min(end, len(lines))):
                inside[k] = True
        current = None
        for k, line in enumerate(lines):
            if inside[k]:
                if current:
                    out.append(current)
                    current = None
                continue
            kind = notice_kind(line["text"]) or ("front_matter" if line["page"] in front_pages else None)
            if kind and (current is None or kind != current["kind"]):
                if current:
                    out.append(current)
                current = {
                    "kind": kind,
                    "language": language,
                    "start": k,
                    "end": k + 1,
                    "pages": [line["page"]] * 2,
                }
            elif current:
                current["end"] = k + 1
                current["pages"][1] = line["page"]
        if current:
            out.append(current)
        if not found and lines and not any(n["language"] == language for n in out):
            kind = next((kind for kind, pattern in NOTICE_ISSUE if pattern.search(issue_name)), None)
            if kind:
                out.append(
                    {
                        "kind": kind,
                        "language": language,
                        "start": 0,
                        "end": len(lines),
                        "pages": [lines[0]["page"], lines[-1]["page"]],
                    }
                )
    return out


def _page_lines(split: list[dict], number: int) -> list[dict]:
    return [line for page in split if page["page"] == number for c in page["columns"] for line in c["lines"]]


def annexes(split: list[dict], roles: dict[int, int]) -> list[dict]:
    """Each annex with its pages and its lines in every language it is printed in."""
    found: dict[int, dict] = {}
    for page in split:
        number = roles.get(page["page"])
        if number is None:
            continue
        annex = found.setdefault(number, {"annex": number, "pages": [], "versions": {}})
        annex["pages"].append(page["page"])
        for column in page["columns"]:
            language = column["language"] or "en"
            annex["versions"].setdefault(language, []).extend(
                {**line, "page": page["page"], "column": (column["x0"], column["x1"])}
                for line in column["lines"]
            )
    for annex in found.values():
        # Its signatures page, after the page that says it is annexed, gives it no language of its own: an
        # annex printed in one column (three languages in it, or one) would otherwise have a version in
        # each other language holding that page alone (2026-12-05: seven such documents). A table is the
        # annex's text: an annex headed in Kinyarwanda and French whose salary table is in English keeps it.
        closed = [
            n for n in annex["pages"] if any(ANNEXED.search(line["text"]) for line in _page_lines(split, n))
        ]
        if closed:
            text_languages = {
                language
                for language, lines in annex["versions"].items()
                if any(
                    line["page"] <= closed[-1] and (line["text"].strip() or line.get("table"))
                    for line in lines
                )
            }
            if text_languages:
                annex["versions"] = {k: v for k, v in annex["versions"].items() if k in text_languages}
        first = next(iter(annex["versions"].values()), [])
        annex["title"] = shortened(" ".join(line["text"] for line in first[:6] if line["text"]), 300)
        annex["headings"] = {language: annex_heading(lines) for language, lines in annex["versions"].items()}
        annex["refers_to"] = next(
            (m.group(1) for line in first[:8] if (m := re.search(r"N\s?[°ºO0]\.?\s*(\S+)", line["text"]))),
            None,
        )
    return list(found.values())


# A running head printed over two lines, without its date or with the date alone ("Official Gazette n°
# Special", "of 30/06/2023"), above an annex's heading.
_ANNEX_RUNNING = re.compile(
    r"(?i)^(?:(?:official\s+gazette|journal\s+officiel|igazeti\s+ya\s+leta)\b"
    r"|(?:of|du|ryo\s+ku\s?wa|yo\s+ku\s?wa)\s+\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{4}\s*$)"
)
# The word an annex's heading may open with, so its title does not say it twice ("Annex: Annex IV: …").
ANNEX_WORD = re.compile(r"(?i)^(?:annex(?:e|es|ure)?|appendix|schedule|umugereka|imigereka)\b")


def annex_heading(lines: list[dict]) -> str:
    """An annex's heading in one language, as its own lines print it: its first lines in capitals
    ("UMUGEREKA WA IV" / "UBURYO BWO GUTANGA IBIREGO NO GUKEMURA IMPAKA", "ANNEXE TABLEAU DE ROUTES"),
    past a running head and never into the text under it; else its first line. Before 2026-11-18 each
    language's annex was titled with the first language's first six lines, text and all: 2,210 French
    annexes carried a Kinyarwanda title."""
    heading: list[str] = []
    for line in lines[:12]:
        text = line["text"].strip()
        if not text or (not heading and (RUNNING_HEAD.search(text) or _ANNEX_RUNNING.match(text))):
            continue
        letters = [c for c in text if c.isalpha()]
        if (
            len(letters) < 2
            or sum(c.isupper() for c in letters) < 0.8 * len(letters)
            or (heading and (PREAMBLE.match(text) or CONTENTS.match(text)))
        ):
            break
        heading.append(text)
    if not heading:
        heading = [next((line["text"].strip() for line in lines if line["text"].strip()), "")]
    return shortened(" ".join(heading), 200)


def streams(split: list[dict], skip: set[int] | frozenset = frozenset()) -> dict[str, list[dict]]:
    """Each language's lines in reading order, each tagged with its page and column (pages in `skip`,
    an annex's, are left out)."""
    out: dict[str, list[dict]] = {language: [] for language in LANGUAGES}
    for page in split:
        if page["page"] in skip:
            continue
        for column in page["columns"]:
            if column["language"] in out:
                for line in column["lines"]:
                    out[column["language"]].append(
                        {**line, "page": page["page"], "column": (column["x0"], column["x1"])}
                    )
    return out


# --- instruments --------------------------------------------------------------------------------------


def _plain_date(text: str) -> str | None:
    for match in DATE.finditer(text):
        day, month = int(match.group(1)), int(match.group(2))
        if 1 <= day <= 31 and 1 <= month <= 12:  # "06-81-1981" is a number, not a date
            return f"{match.group(3)}-{month:02d}-{day:02d}"
    return None


def _instrument_number(printed: str) -> str:
    """A number as printed in a heading, in one spelling: "001 BIS /2021" -> "001bis/2021"."""
    number = re.sub(r"\s*/\s*", "/", printed).rstrip(".,;:")
    return re.sub(r"(\d)\s*(bis|ter)\b", lambda m: m.group(1) + m.group(2).lower(), number, flags=re.I)


def shortened(text: str, limit: int) -> str:
    """Text cut to at most `limit` characters at a word, marked "…" where it was cut."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if not text[limit - 1].isspace():  # cut inside a word: back to the word before it
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + "…"


def _title_goes_on(lines: list[dict], i: int) -> bool:
    """Whether line i goes on a title begun on the line just above it, in its column (TITLE_GOES_ON)."""
    above, line = (lines[i - 1], lines[i]) if i else (None, None)
    if above is None or above.get("page") != line.get("page"):
        return False
    # Where the page's columns were not told apart, the line before can be another language's, beside
    # it ("AUTHORISING THE" left of "LOI N° 28/2008"): only the line above, overlapping it, goes on.
    if all(key in row for row in (above, line) for key in ("x0", "x1", "y0", "y1")):
        height = max(above["y1"] - above["y0"], 1.0)
        if above["x1"] <= line["x0"] or line["x1"] <= above["x0"]:
            return False
        if not 0 < line["y0"] - above["y0"] <= 2.5 * height:
            return False
    text = above["text"].strip()
    letters = [c for c in text if c.isalpha()]
    if not letters or sum(c.isupper() for c in letters) < 0.8 * len(letters):
        return False
    if TITLE_GOES_ON.search(text):
        return True
    pieces = text.split()
    spaced = sum(len(piece) <= 2 for piece in pieces) * 2 >= len(pieces) >= 4
    return spaced and bool(AMENDS_SPACED.search("".join(pieces)))


def openings(lines: list[dict], language: str) -> list[dict]:
    """Where each instrument begins in one language: its heading, kind, number, date and title."""
    found = []
    i = 0
    while i < len(lines):
        text = lines[i]["text"].strip().translate(_HEADING_APOSTROPHE)
        joined = 1
        match = OPENING[language].match(text)
        constitution = CONSTITUTION[language].match(text)
        if not (match or constitution) and (
            re.search(r"\bN\s?[°ºO0\uf0b0]\.?$", text)  # the number on the next line
            or KIND_ALONE[language].match(text)  # the kind alone, its number or date on the next line
            or CONSTITUTION_BEGUN[language].match(text)
            or KIND_HEAD.match(text)  # the kind's words begun, going on over the next line or two
        ):
            for more in (2, 3):
                if i + more > len(lines) or any(
                    line.get("page") != lines[i].get("page") for line in lines[i : i + more]
                ):
                    break
                text = " ".join(line["text"].strip() for line in lines[i : i + more]).translate(
                    _HEADING_APOSTROPHE
                )
                match = OPENING[language].match(text)
                constitution = CONSTITUTION[language].match(text)
                if match or constitution:
                    joined = more
                    break
        amended = bool(constitution) and i > 0 and CONSTITUTION_AMENDED.match(lines[i - 1]["text"].strip())
        if not (match or constitution) or (not amended and _title_goes_on(lines, i)):
            i += 1
            continue
        heading = [line["text"].strip() for line in lines[i : i + joined]]
        j = i + joined
        # The title runs on in capitals until the contents, the first non-capital line or a division or
        # article heading, and never past HEADING_MAX: a ratification law's title in a narrow column
        # takes a dozen lines, so no count of lines bounds it. A title begun at the foot of a page goes
        # on over the next page's running head, which the Gazette sometimes misspells ("Oficcial
        # Gazette nº 53 of 31/12/2012"), so its date is the instrument's, never the issue's.
        while j < len(lines) and len(" ".join(heading)) < HEADING_MAX:
            text = lines[j]["text"].strip()
            if lines[j].get("page") != lines[j - 1].get("page") and RUNNING_HEAD.search(text):
                j += 1
                continue
            if _year_of_title(heading[-1], text):
                heading.append(text)
                j += 1
                continue
            letters = [c for c in text if c.isalpha()]
            if (
                CONTENTS.match(text)
                or CONTENTS_WORDS.match(text)
                or not letters
                or sum(c.isupper() for c in letters) < 0.8 * len(letters)
                or STANDARD_ARTICLE[language].match(text)
                or any(pattern.match(text) for _, pattern in DIVISIONS[language])
            ):
                break
            heading.append(text)
            j += 1
        title = " ".join(heading)
        # Its date is the first printed in its opening lines, never one a long title goes on to cite
        # (the date of an agreement it ratifies).
        opening = " ".join(heading[:8])
        word = match.group(1).replace("'", "’").upper() if match else ""
        word = (
            word.replace("ARRETE", "ARRÊTÉ")
            .replace("PRESIDENTIEL", "PRÉSIDENTIEL")
            .replace("MINISTERIEL", "MINISTÉRIEL")
            .replace("REGLEMENT", "RÈGLEMENT")
            .replace("DECRET", "DÉCRET")
            .replace("LEGISLATIVE", "LÉGISLATIVE")
            .replace("PRESIDENT DE", "PRÉSIDENT DE")
            .replace("SUPREME", "SUPRÊME")
            .replace("SUPRÊME COURT", "SUPREME COURT")
        )
        date = _plain_date(opening) or spoken_date(opening)
        number = _instrument_number(match.group(2) or "") if match else "constitution"
        if number.endswith("-"):  # broken over the line at its hyphen: "N°001/R/STD-" / "CMR/RURA/018 OF …"
            more = re.search(re.escape(number) + r"\s+([A-Z0-9][\w./-]*)", title)
            if more:
                number += more.group(1).rstrip(".,;:")
        if not number:
            # An older law known by its date: the date is its key across the languages.
            if not date:
                i += 1
                continue
            number = date
        found.append(
            {
                "start": i,
                "kind": KIND.get(word, "other") if match else "constitution",
                "number": number,
                "date": date,
                "title": title,
                "page": lines[i]["page"],
            }
        )
        i = j
    return found


def _title_letters(title: str) -> str:
    """A title's letters alone, in capitals: what a reprint keeps however it spoils spaces, signs or figures."""
    return "".join(c for c in unicodedata.normalize("NFKD", title.upper()) if c.isalpha())


def _real_number(number: str, date: str | None) -> bool:
    return any(c.isdigit() for c in number) and number != date


def _number_weight(number: str) -> tuple[int, int]:
    """Which of two printings of a number is the fuller: the more figures, then the longer."""
    return sum(c.isdigit() for c in number), len(number)


def _continued_openings(lines: list[dict], found: list[dict]) -> list[dict]:
    """A language's openings without the reprints the key cannot join: an opening that holds only its title
    over a contents list, and no body, goes on under the next opening of its kind whose title has the same
    words, however that reprint spoils its number or date ("N°° 001/08.11", "OF 20/02/2017" for "OF
    22/02/2017", "ARRÊTÉMINISTÉRIELN°", "N007/03" read "07/03"): of two numbers that agree it keeps the longer.
    Two numbers each read in full that do not agree stay two instruments.
    Before 2026-11-19 the reprint began an instrument of its own: the first held the contents alone and the
    body went under a number made from the date or the sign (Iteka rya Minisitiri n° 001/08.11, 2014)."""
    out: list[dict] = []
    for opening in found:
        if out:
            before = out[-1]
            end = opening["start"]
            if (
                not before["has_body"]
                and before["kind"] == opening["kind"]
                and any(CONTENTS.match(line["text"].strip()) for line in lines[before["start"] : end])
                and not (
                    _real_number(before["number"], before.get("date"))
                    and _real_number(opening["number"], opening.get("date"))
                    and not numbers_agree(before["number"], opening["number"])
                )
            ):
                a, b = _title_letters(before["title"])[:120], _title_letters(opening["title"])[:120]
                if a and b and SequenceMatcher(None, a, b).ratio() >= 0.9:
                    before["has_body"] = before["has_body"] or opening["has_body"]
                    if _real_number(opening["number"], opening.get("date")) and (
                        not _real_number(before["number"], before.get("date"))
                        or _number_weight(opening["number"]) > _number_weight(before["number"])
                    ):
                        # of two that agree, the one printed whole: "N007/03" over the contents read
                        # "07/03" and "007/03" over the body; "004/Mininter/11" then "04/Mininter/11";
                        # never a reprint that lost its figures ("N° 56/01 RYO KU WA" then "N°56/RYO KU")
                        before["number"] = opening["number"]
                    continue
        out.append(opening)
    return out


def instruments(issue_streams: dict[str, list[dict]]) -> list[dict]:
    """The instruments of an issue, each with its title and line range in every language it is
    printed in, matched across languages by number."""
    by_number: dict[str, dict] = {}
    order: list[str] = []
    for language in LANGUAGES:
        lines = issue_streams[language]
        found = openings(lines, language)
        for k, opening in enumerate(found):
            end = found[k + 1]["start"] if k + 1 < len(found) else len(lines)
            opening["has_body"] = any(
                PREAMBLE.match(line["text"].strip()) or BODY.match(line["text"].strip())
                for line in lines[opening["start"] : end]
            )
        found = _continued_openings(lines, found)
        for k, opening in enumerate(found):
            end = found[k + 1]["start"] if k + 1 < len(found) else len(lines)
            key = _key(by_number, opening, language)
            if key not in by_number:
                by_number[key] = {
                    "number": opening["number"],  # as printed; the key also tells the kind where it must
                    "kind": opening["kind"],
                    "date": opening["date"],
                    "versions": {},
                }
                order.append(key)
            entry = by_number[key]
            if entry["kind"] == "other" or (
                # Kinyarwanda's "AMABWIRIZA" says only rules; English and French say which (instructions,
                # practice directions), and the instrument is that.
                entry["kind"] == "regulations" and opening["kind"] in RULES_NAMED
            ):
                entry["kind"] = opening["kind"]
            entry["date"] = entry["date"] or opening["date"]
            if language in entry["versions"]:
                # The title printed again (over the body, after the contents): the same instrument, whose
                # body is under this second title. Before 2026-10-29 the body was not noted, so a run of
                # orders with one title and date ("… APPOINTING A DIRECTOR") was taken for one law printed
                # with several numbers and merged (_same_title_other_number): Gazette n° 14 of 04/04/2016
                # gave 9 of its 22 orders.
                entry["versions"][language]["end"] = end
                entry["versions"][language]["pages"][1] = lines[end - 1]["page"]
                entry["versions"][language]["has_body"] = (
                    entry["versions"][language]["has_body"] or opening["has_body"]
                )
                continue
            entry["versions"][language] = {
                "title": opening["title"],
                "kind": opening["kind"],  # as this language names it (_key)
                "has_body": opening["has_body"],
                "start": opening["start"],
                "end": end,
                "pages": [lines[opening["start"]]["page"], lines[end - 1]["page"]],
            }
    found = [by_number[key] for key in order]
    found = _join_dated(found)
    # A title over the contents and the same title over the body printed with another number ("LAW N°
    # 066/2024" then "LAW N° 064/2024", same date and words) are one instrument: kept as one, both
    # numbers recorded for the reviewer to settle.
    merged: list[dict] = []
    for entry in found:
        previous = merged[-1] if merged else None
        if previous and _same_title_other_number(previous, entry):
            for language, version in entry["versions"].items():
                if language in previous["versions"]:
                    version["start"] = previous["versions"][language]["start"]
                    version["pages"][0] = previous["versions"][language]["pages"][0]
            entry["also_printed_as"] = previous["number"]
            merged[-1] = entry
        else:
            merged.append(entry)
    return merged


# The kinds English and French name what Kinyarwanda's "AMABWIRIZA" (regulations) calls only rules.
RULES_NAMED = ("instructions", "practice_direction")


def _kinds_agree(a: str, b: str) -> bool:
    """Whether two openings' kinds can be one instrument's: the same kind, one unknown ("other"), or
    Kinyarwanda's regulations and the instructions or practice direction English and French name."""
    return a == b or "other" in (a, b) or ("regulations" in (a, b) and bool({a, b} & set(RULES_NAMED)))


def _key(by_number: dict[str, dict], opening: dict, language: str) -> str:
    """Which instrument an opening is, across the issue's languages (findings 2026-11-16, item 44): its
    number, but kind and number where another kind of instrument has that number in the issue (Law
    n° 001/2024 and Order n° 001/2024 are two instruments); and for one known only by its date, a second
    one of that date with its own body is another instrument, matched across languages by its place
    among them.

    Two kinds are two instruments only where one language prints both, or the second kind is already
    known: the languages often name one instrument by different kinds ("AMABWIRIZA" is regulations,
    its English "INSTRUCTIONS" instructions), and splitting them left two one-language works whose
    French pages a neighbour took (2026-11-16-b: Instructions n° 002/2010 and n° 01/11/AG/16). A
    language's title printed again (over the contents, then over the body) is the same kind as before.
    A number printed with a leading nought in one language and without in another ("06/1988", "6/1988":
    rw-law-06-1988, 2026-12-11) is one number, where that language has no version of it yet and the
    kinds agree (_kinds_agree: Law n° 01/2010 and Order n° 1/2010 stay two; regulations n° 06/2010 and
    instructions n° 6/2010 are one)."""
    key, kind = opening["number"], opening["kind"]
    if key and key not in by_number:
        key = next(
            (
                other
                for other, held in by_number.items()
                if "|" not in other
                and "#" not in other
                and number_key(other) == number_key(key)
                and language not in held["versions"]
                and _kinds_agree(held["kind"], kind)
            ),
            key,
        )
    held = by_number.get(key)
    if (
        held is not None
        and kind != "other"
        and held["kind"] not in ("other", kind)
        and (
            f"{kind}|{key}" in by_number
            or held["versions"].get(language, {}).get("kind", kind) not in ("other", kind)
        )
    ):
        key = f"{kind}|{key}"
    if opening["number"] == opening.get("date"):
        base, n = key, 1
        while (
            (held := by_number.get(key)) is not None
            and language in held["versions"]
            and held["versions"][language]["has_body"]
            and opening["has_body"]
        ):
            n += 1
            key = f"{base}#{n}"
    return key


def _pages_overlap(a: list[int], b: list[int]) -> int:
    return max(0, min(a[1], b[1]) - max(a[0], b[0]) + 1)


def _join_dated(found: list[dict]) -> list[dict]:
    """An instrument one language printed without its number (known there by its date only) and the
    same instrument in other languages by its number: one instrument, when the date is the same, their
    languages differ and their pages overlap (2026-10-29: Practice Directions n° 002/2025 became two)."""
    out = []
    for entry in found:
        if entry["number"] != entry.get("date"):
            out.append(entry)
            continue
        pages = [
            min(v["pages"][0] for v in entry["versions"].values()),
            max(v["pages"][1] for v in entry["versions"].values()),
        ]
        twin = next(
            (
                other
                for other in found
                if other is not entry
                and other["number"] != other.get("date")
                and other.get("date") == entry["date"]
                and not set(other["versions"]) & set(entry["versions"])
                and any(_pages_overlap(v["pages"], pages) for v in other["versions"].values())
            ),
            None,
        )
        if twin is None:
            out.append(entry)
        else:
            twin["versions"].update(entry["versions"])
    return out


def cut_runons(issue_streams: dict[str, list[dict]], found: list[dict], slack: float = 12.0) -> None:
    """A version that ran on over the next instrument, whose heading in its language was not recognised
    ("ARRÊTÉ PRÉSIDENTIAL Nº 094/01", "ITEKA … N o 82/03"; 2026-10-31: about 250 works), ends where that
    instrument begins in the other languages: on the same page, at the same height, the languages being
    printed side by side. That instrument must be found in two other languages, and not be this one
    read again with its number written otherwise. What it gave up is then that instrument's version in its language
    (fill_by_page). Marked "cut_by_page" for the reviewer to check its end."""
    for entry in found:
        for language, version in entry["versions"].items():
            lines = issue_streams.get(language, [])
            if not lines or version["start"] >= len(lines):
                continue
            first = lines[version["start"]]
            starts = []
            for other in found:
                # Only a text found in two other languages, and never the same text read twice with its
                # number written otherwise ("59/08.11" and "59/08/11").
                if (
                    other is entry
                    or language in other["versions"]
                    or len(other["versions"]) < 2
                    or numbers_agree(other.get("number"), entry.get("number"))
                ):
                    continue
                for lang, v in other["versions"].items():
                    head = (
                        issue_streams.get(lang, [])[v["start"]]
                        if v["start"] < len(issue_streams.get(lang, []))
                        else None
                    )
                    if head is None:
                        continue
                    at = (head["page"], head.get("y0", 0.0))
                    if (first["page"], first.get("y0", 0.0)) < at and head["page"] <= version["pages"][-1]:
                        starts.append(at)
            if not starts:
                continue
            page, y = min(starts)
            cut = next(
                (
                    k
                    for k in range(version["start"] + 1, min(version["end"], len(lines)))
                    if lines[k]["page"] > page
                    or (lines[k]["page"] == page and lines[k].get("y0", 0.0) >= y - slack)
                ),
                None,
            )
            if cut is None or cut <= version["start"]:
                continue
            version["end"] = cut
            version["pages"] = [version["pages"][0], lines[cut - 1]["page"]]
            version["cut_by_page"] = True


def fill_by_page(issue_streams: dict[str, list[dict]], found: list[dict], min_words: int = 20) -> None:
    """A language printed beside an instrument whose heading in that language was not recognised: the
    run of its lines in no instrument, on the pages the instrument's other languages share, is that
    language's version, marked found by its pages ("by_page") for the reviewer to check. The languages
    of the Gazette are printed side by side, so their pages are the same."""
    for language, lines in issue_streams.items():
        taken = [False] * len(lines)
        for entry in found:
            version = entry["versions"].get(language)
            if version:
                for k in range(version["start"], min(version["end"], len(lines))):
                    taken[k] = True
        k = 0
        while k < len(lines):
            if taken[k]:
                k += 1
                continue
            start = k
            while k < len(lines) and not taken[k]:
                k += 1
            run = lines[start:k]
            if sum(len(line["text"].split()) for line in run) < min_words:
                continue
            pages = [run[0]["page"], run[-1]["page"]]
            candidates = [
                (sum(_pages_overlap(v["pages"], pages) for v in entry["versions"].values()), n)
                for n, entry in enumerate(found)
                if language not in entry["versions"] and entry["versions"]
            ]
            best = max(candidates, default=(0, None))
            if best[0] <= 0:
                continue
            # Its title from its own capitals, never a contents line's ("- KOABISHI……43").
            heading = [
                line["text"].strip()
                for line in run[:6]
                if _capitals(line["text"]) and not LEADERS_TO_PAGE.search(line["text"])
            ][:4]
            found[best[1]]["versions"][language] = {
                "title": " ".join(heading)
                or found[best[1]]["versions"][next(iter(found[best[1]]["versions"]))]["title"],
                "has_body": True,
                "start": start,
                "end": k,
                "pages": pages,
                "by_page": True,
            }


def whole_file(
    issue_streams: dict[str, list[dict]], kind: str, number: str, date: str | None, title: str
) -> list[dict]:
    """A file that is one instrument whose heading the openings do not know (an RLRC copy of an
    older text): one entry over each language printed in it, its title from the source's listing,
    marked so that the reviewer checks it."""
    versions = {}
    for language, lines in issue_streams.items():
        if sum(len(line["text"].split()) for line in lines) >= 20:  # the language is printed here
            versions[language] = {
                "title": title,
                "has_body": True,
                "start": 0,
                "end": len(lines),
                "pages": [lines[0]["page"], lines[-1]["page"]],
            }
    if not versions:
        return []
    return [{"number": number, "kind": kind, "date": date, "versions": versions, "title_from_listing": True}]


def _same_title_other_number(first: dict, second: dict) -> bool:
    if (
        first["kind"] != second["kind"]
        or first["date"] != second["date"]
        or first["number"] == second["number"]
    ):
        return False
    shared = set(first["versions"]) & set(second["versions"])
    if not shared:
        return False

    def words(entry, language):
        return re.sub(r"\bN\s?[°ºO0]\.?\s*\S+", "", entry["versions"][language]["title"]).split()

    # Only a title with no body of its own (no "We, …"): a contents list waiting for its law.
    return all(
        not first["versions"][language]["has_body"]
        and first["versions"][language]["end"] == second["versions"][language]["start"]
        and words(first, language) == words(second, language)
        for language in shared
    )


# --- structure ----------------------------------------------------------------------------------------


# Numbered items within an article: "1º", "2°", "(1)", "(a)", "a)"; a text layer sometimes gives the
# ordinal sign as a plain "o" set close to the number ("1o").
ITEM = re.compile(r"^(\d{1,2}\s?[º°]|\d{1,2}o(?=\s)|\(\d{1,2}\)|\([a-z]\)|[a-z]\))\s*(\S.*)$")


def _capitals(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) >= 0.8 * len(letters)


ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50}


def _number(word: str) -> str:
    """An article's number in figures: "mbere"/"One"/"premier" are 1, "XIV" is 14."""
    if re.fullmatch(ONE, word, re.I):
        return "1"
    if re.fullmatch(ROMAN, word):
        values = [ROMAN_VALUES[c] for c in word]
        return str(sum(-v if i + 1 < len(values) and v < values[i + 1] else v for i, v in enumerate(values)))
    return word


def _wrapped(lines: list[dict], at: int, test) -> bool:
    """Whether line `at` passes `test` alone or read with the next line or two of its page: a narrow
    column wraps the minister's line ("The Minister of Finance and Economic" / "Planning;") and the
    title printed again after the contents ("MINISTERIAL ORDER Nº" / "008/26/10/TC OF 24/09/2026").
    Before 2026-11-18 such a version never left its contents list, and each article of its body was
    read as one more entry of it (the English and French of Ministerial Order 008/26/10/TC)."""
    for more in (1, 2, 3):
        if at + more > len(lines) or any(
            line.get("page") != lines[at].get("page") or line.get("table") for line in lines[at : at + more]
        ):
            return False
        if test(" ".join(line["text"].strip() for line in lines[at : at + more])):
            return True
    return False


def structure(lines: list[dict], language: str, part: str = "heading") -> list[dict]:
    """Nodes of one language version: the heading, the contents, the preamble, divisions, articles
    and their paragraphs (a paragraph ends where the line spacing opens up). An annex starts in its
    body (part="body"): it has no contents list or preamble of its own to wait for."""
    nodes: list[dict] = []
    cover: list[dict] = []  # the blocks of a cover opening the version, one of which is its title
    previous = None
    signing = False  # from the date above the signatures, each line its own: "(sé)", a name, an office
    for at, line in enumerate(lines):
        if line.get("table"):
            nodes.append(
                {
                    "kind": "table",
                    "caption": "",
                    **line["table"],
                    "page": line["page"],
                    "lines": [line],
                    "differences": list(line.get("differences", [])),
                }
            )
            previous = line
            continue
        text = line["text"].strip()
        if not text:
            continue
        if line.get("cover"):
            # A cover (an RLRC file's: the title in each language, the languages it was translated
            # from, where it was adopted, the order ratifying it, its Gazette) in its blocks as printed:
            # one block is the title (cover_title), every other a paragraph. It never runs on into one
            # heading, nor into the title printed again on the next page.
            last = nodes[-1] if nodes else None
            joins = (
                last is not None
                and previous is not None
                and previous.get("cover")
                and last.get("lines", [None])[-1] is previous
                and previous["page"] == line["page"]
                and previous.get("across") == line.get("across")
                and line["y0"] - previous["y1"] < 0.7 * (line["y1"] - line["y0"])
            )
            if joins:
                last["text"] += " " + text
                last["lines"].append(line)
                last.setdefault("differences", []).extend(line.get("differences", []))
            else:
                nodes.append(
                    {
                        "kind": "paragraph",
                        "level": "paragraph",
                        "text": text,
                        "page": line["page"],
                        "lines": [line],
                        "differences": list(line.get("differences", [])),
                    }
                )
                if part == "heading" and not any(n["kind"] == "heading" for n in nodes):
                    cover.append(nodes[-1])
            previous = line
            continue
        if part != "heading" and KIGALI.match(text):
            signing = True
        if signing and (ARTICLE[language].match(text) or any(p.match(text) for _, p in DIVISIONS[language])):
            signing = False
        if signing:
            nodes.append(
                {
                    "kind": "paragraph",
                    "level": "paragraph",
                    "text": text,
                    "page": line["page"],
                    "lines": [line],
                    "differences": list(line.get("differences", [])),
                }
            )
            previous = line
            continue
        if part == "heading" and CONTENTS.match(text):
            part = "contents"
            nodes.append(
                {"kind": "heading", "level": "heading-1", "text": text, "page": line["page"], "lines": [line]}
            )
            previous = line
            continue
        if (
            part == "heading"
            and nodes
            and nodes[-1]["kind"] == "heading"
            and previous is not None
            and (previous["page"] != line["page"] or len(nodes[-1]["text"]) > HEADING_MAX)
        ):
            # The title cannot go on: whatever opened the body was not recognised (a treaty's "The
            # State Parties", an order without a minister's line). Read the rest as the body.
            part = "body"
        if part in ("heading", "contents") and _wrapped(lines, at, lambda t: PREAMBLE.match(t)):
            part = "body"
        if part == "contents" and BODY.match(text):
            # Its enacting words ("ORDERS:", "ARRÊTE :"): no contents list goes on past them.
            part = "body"
        if part == "contents" and _wrapped(
            lines, at, lambda t: OPENING[language].match(t) or CONSTITUTION[language].match(t)
        ):
            # The title printed again after the contents opens the body (orders have no "We, …").
            nodes.append(
                {"kind": "heading", "level": "heading-1", "text": text, "page": line["page"], "lines": [line]}
            )
            part = "body"
            previous = line
            continue
        node = None
        if part in ("body", "contents"):
            article = ARTICLE[language].match(text)
            if article:
                title = (article.group(2) or article.group(3) or "").strip()
                node = {
                    "kind": "heading" if part == "body" else "list_item",
                    "level": "heading-3" if part == "body" else "list_item",
                    "text": title,
                    "marker": text[: len(text) - len(title)].strip() if title else text,
                    "article": _number(article.group(1)),
                    "page": line["page"],
                }
                if part == "body" and not STANDARD_ARTICLE[language].match(text):
                    node["unusual"] = True
            else:
                for division, pattern in DIVISIONS[language]:
                    match = pattern.match(text)
                    if match:
                        node = {
                            "kind": "heading" if part == "body" else "list_item",
                            "level": "heading-2" if part == "body" else "list_item",
                            "text": text,
                            "division": division,
                            "page": line["page"],
                        }
                        break
        # Lines of one paragraph sit 0 to 3 pt apart, paragraphs 14 pt or more: a gap under
        # seven tenths of the line's own height continues the paragraph.
        close = (
            previous is not None
            and previous["page"] == line["page"]
            and line["y0"] - previous["y1"] < 0.7 * (line["y1"] - line["y0"])
        )
        # A number opens an item only where a new paragraph could start: after a gap, or after a line
        # ending ":" or ";". "… for a period of three" then "(3) years …" is one sentence wrapped.
        opens = not close or previous is None or previous["text"].rstrip().endswith((":", ";", "."))
        if node is None and part == "body" and opens:
            item = ITEM.match(text)
            if item:
                node = {
                    "kind": "list_item",
                    "level": "list_item",
                    "text": item.group(2),
                    "marker": item.group(1),
                    "ordered": True,
                    "page": line["page"],
                }
        if node is None:
            last = nodes[-1] if nodes else None
            # A heading's title, a division's name or a contents entry that wraps onto the next line.
            wraps = (
                last is not None
                and close
                and last["kind"] in ("heading", "list_item")
                and last["lines"][-1] is previous
                and (
                    last.get("division")
                    or (last.get("article") and last["text"])
                    or last["kind"] == "list_item"
                    or (last["level"] == "heading-1" and _capitals(text))
                )
            )
            if part == "heading" and last is not None and last["kind"] == "heading":
                last["text"] += " " + text
                last["lines"].append(line)
                last.setdefault("differences", []).extend(line.get("differences", []))
            elif wraps or (last is not None and last["kind"] == "paragraph" and close):
                last["text"] += " " + text
                last["lines"].append(line)
                last.setdefault("differences", []).extend(line.get("differences", []))
            else:
                kind = "heading" if part == "heading" else "paragraph"
                level = "heading-1" if part == "heading" else "paragraph"
                nodes.append(
                    {
                        "kind": kind,
                        "level": level,
                        "text": text,
                        "page": line["page"],
                        "lines": [line],
                        "differences": list(line.get("differences", [])),
                    }
                )
        else:
            node["lines"] = [line]
            node["differences"] = list(line.get("differences", []))
            nodes.append(node)
        previous = line
    for node in nodes:
        if node["kind"] != "table":
            node["text"] = re.sub(r"\s+", " ", node["text"]).strip()
    title = cover_title(cover, language)
    if title is not None:
        title["kind"], title["level"] = "heading", "heading-1"
    return nodes


def cover_title(blocks: list[dict], language: str) -> dict | None:
    """A cover's title among its blocks: the first in capitals in the version's own language, else the
    first in capitals whose language is not told (Kinyarwanda's marker words are rarer in a title), else
    the first in capitals. A trilingual cover gives each version every language's title."""
    capitals = [block for block in blocks if _capitals(block["text"])]
    told = [line_language(block["text"]) for block in capitals]
    return next(
        (b for b, lang in zip(capitals, told, strict=True) if lang == language),
        next(
            (b for b, lang in zip(capitals, told, strict=True) if lang is None),
            capitals[0] if capitals else None,
        ),
    )


def table_cells(node: dict) -> list[str]:
    return [cell["text"] for row in node.get("header_rows", []) + node.get("body_rows", []) for cell in row]


def article_numbers(nodes: list[dict]) -> list[str]:
    return [n["article"] for n in nodes if n.get("article") and n["kind"] == "heading"]


def alignment(versions: dict[str, list[dict]]) -> dict:
    """Whether the language versions carry the same articles in the same order; where they do not,
    which articles are missing from or extra in each language, against the Kinyarwanda."""
    numbers = {language: article_numbers(nodes) for language, nodes in versions.items()}
    reference = numbers.get("rw") or next(iter(numbers.values()), [])
    issues = {}
    for language, found in numbers.items():
        if found != reference:
            issues[language] = {
                "missing": [n for n in reference if n not in found],
                "extra": [n for n in found if n not in reference],
                "count": len(found),
            }
    return {"articles": {k: len(v) for k, v in numbers.items()}, "aligned": not issues, "differences": issues}


# --- the reading the workbench reviews --------------------------------------------------------------------


def flag_differences(versions: dict[str, list[dict]]) -> None:
    """Mark, on each language version's nodes, what a reviewer must look at: an article the other
    languages have and this one lacks (or has twice), and a heading printed in an unusual form. The
    other languages' headings are given beside it for comparison, never as a replacement."""
    numbers = {language: article_numbers(nodes) for language, nodes in versions.items()}
    every: list[str] = []
    for found in numbers.values():
        for n in found:
            if n not in every:
                every.append(n)
    headings = {
        language: {n["article"]: n for n in nodes if n.get("article") and n["kind"] == "heading"}
        for language, nodes in versions.items()
    }
    for language, nodes in versions.items():
        body = [n for n in nodes if n.get("article") and n["kind"] == "heading"]
        seen: set[str] = set()
        for node in body:
            if node["article"] in seen:
                node.setdefault("flags", []).append(
                    {
                        "severity": "high",
                        "kind": "not_aligned",
                        "primary": node["marker"],
                        "note": "printed twice",
                    }
                )
            seen.add(node["article"])
            if node.get("unusual"):
                node.setdefault("flags", []).append(
                    {"severity": "low", "kind": "heading_form", "primary": node["marker"]}
                )
            # A title that runs on may have taken in the first line of the article where the
            # Gazette left no space after the heading.
            if len(node["text"]) > 150 or re.search(r"[.;:]\s+[A-ZÀ-Ý]|[.;]$", node["text"]):
                node.setdefault("flags", []).append(
                    {"severity": "low", "kind": "heading_long", "primary": node["text"][:80]}
                )
        for k, number in enumerate(every):
            if number in numbers[language]:
                continue
            following = next(
                (headings[language][n] for n in every[k + 1 :] if n in headings[language]),
                body[-1] if body else None,
            )
            if following is None:
                continue
            others = {
                LANGUAGE_NAMES[other]: f"{h[number]['marker']} {h[number]['text']}".strip()
                for other, h in headings.items()
                if other != language and number in h
            }
            following.setdefault("flags", []).append(
                {
                    "severity": "high",
                    "kind": "not_aligned",
                    "primary": "",
                    "missing": number,
                    "others": others,
                }
            )


def _tokens(text: str | None) -> int:
    return len((text or "").split())


def _box(lines: list[dict], size: tuple) -> list[float]:
    """Where lines sit on the page image, in fractions of the page. A size may carry, third, the turn its
    page was given to read sideways text (gazette_layout.upright): the box is turned back by as much,
    onto the page as its image shows it."""
    width, height = size[:2]
    box = [
        round(min(line["x0"] for line in lines) / width, 4),
        round(min(line["y0"] for line in lines) / height, 4),
        round(max(line["x1"] for line in lines) / width, 4),
        round(max(line["y1"] for line in lines) / height, 4),
    ]
    turn = size[2] if len(size) > 2 else 0
    if turn:
        box = [round(v, 4) for v in gazette_layout.turn_box(box, 360 - turn)]
    return box


# The same printed sign read as two characters ("nº", "n°"; the apostrophe of "n’amategeko" read as the
# letter "ʼ"), and an OCR's Greek or Cyrillic look-alikes of Latin letters ("ΝΟΜΙΝΑTION", "КOAANA"):
# never differences of the text.
LOOK_ALIKE = str.maketrans(
    {"º": "°", "ª": "a", "ʼ": "’", "ʻ": "’", "‘": "’", "`": "’", "´": "’"}
    | dict(
        zip(
            "ΑΒΕΖΗΙΚΜΝΟΡΤΥΧαβεικνορτυχАВЕКМНОРСТУХаеорсухі",
            "ABEZHIKMNOPTYXabeiknoptyxABEKMHOPCTYXaeopcyxi",
            strict=True,
        )
    )
)


# "Nº 12" however printed or read: the raised o a separate letter ("N o 12"), or run in ("No 12"); and
# the ordinal sign after a number, its o apart ("1 o Ms. …" for "1º Ms. …").
NUMBER_SIGN = re.compile(r"\b([Nn])(?:\s*[o°]|°)(?=\s*\d)")
ORDINAL = re.compile(r"\b(\d{1,3})\s?o\b")
# Below this mean confidence of its words, Google's OCR of a line is no check: the image is too unclear
# there (a smudged or faint print it misreads as other words), and the line is flagged as unchecked.
CLEAR = 0.6


def _checked_words(text: str) -> list[str]:
    from ingestion.native import words

    return words(ORDINAL.sub(r"\1°", NUMBER_SIGN.sub(r"\1°", text.translate(LOOK_ALIKE))))


def _upright_words(words: list[dict], turn: int) -> list[dict]:
    """The OCR's words (fractions of the page image) placed on the page turned upright by `turn`."""
    if not turn:
        return words
    out = []
    for w in words:
        x0, y0, x1, y1 = gazette_layout.turn_box((w["x0"], w["y0"], w["x1"], w["y1"]), turn)
        out.append({**w, "x0": x0, "y0": y0, "x1": x1, "y1": y1})
    return out


def check_text_layer(
    nodes: list[dict], ocr_pages: dict[int, dict], sizes: dict[int, tuple[float, float]]
) -> set[int]:
    """Born-digital pages checked against an independent reading (CPR-01, DIG-01): each printed line the
    text layer gave, against the words Google's OCR read inside the same box on the page image. A unit
    whose lines differ is flagged as a scanned page's differences are: words read otherwise
    (``text_layer_differs``, medium; a number or negation among them sends the page to full review) and
    accents the page prints but the text layer lacks (``accents_missing``, low). A line the OCR read
    with a mean confidence below CLEAR is no check (``check_unclear``, low): the page is still not
    passed as agreed. A number or negation
    the OCR reads in a line that the layer lacks is a difference too; other words only it reads are
    not (specks, the next column's edge). The text stays the layer's: the check never changes a word.
    Table cells are not checked: a table's page is reviewed whole. Returns the pages checked."""
    from ingestion.compare import NEGATIONS
    from ingestion.native import align

    checked: set[int] = set()
    for node in nodes:
        worded, accents, unclear = [], [], []
        for line in node.get("lines", []):
            page = ocr_pages.get(line["page"])
            if page is None or line.get("table"):
                continue
            checked.add(line["page"])
            size = sizes[line["page"]]
            x0, y0, x1, y1 = _box([line], size[:2])  # on the page as it reads, turned upright
            pad = (y1 - y0) * 0.3
            found = [
                w
                for w in _upright_words(page["words"], size[2] if len(size) > 2 else 0)
                if x0 - 0.003 <= (w["x0"] + w["x1"]) / 2 <= x1 + 0.003
                and y0 - pad <= (w["y0"] + w["y1"]) / 2 <= y1 + pad
            ]
            mine = _checked_words(line["text"])
            if not mine:
                continue
            seen = [w["text"] for w in found]
            missing, extra = align(_checked_words(" ".join(seen)), mine)["unmatched"]
            # A word both readings have, read in another order (a neighbouring line's edge), is no difference.
            missing, extra = (
                list((Counter(missing) - Counter(extra)).elements()),
                list((Counter(extra) - Counter(missing)).elements()),
            )
            risky = [w for w in extra if w.isdigit() or w in NEGATIONS]
            if not missing and not risky:
                continue
            if found and sum(w.get("confidence", 1.0) for w in found) / len(found) < CLEAR:
                unclear.append((line["text"], " ".join(seen)))
            elif missing and sorted(map(_fold, missing)) == sorted(map(_fold, extra)):
                accents.append((" ".join(missing), " ".join(extra)))
            else:
                worded.append((" ".join(missing) or "∅", " ".join(extra) or "∅"))
        for kind, severity, group in (
            ("accents_missing", "low", accents),
            ("check_unclear", "low", unclear),
            ("text_layer_differs", "medium", worded),
        ):
            if group:
                node.setdefault("flags", []).append(
                    {
                        "severity": severity,
                        "kind": kind,
                        "primary": "; ".join(kept for kept, _ in group)[:400],
                        "others": {"Google OCR": "; ".join(other for _, other in group)[:400]},
                    }
                )
    return checked


def reading(
    nodes: list[dict],
    furniture_by_page: dict[int, list[str]],
    source_sha256: str,
    checks: dict,
    sizes: dict[int, tuple[float, float]] | None = None,
    scanned: set[int] | frozenset = frozenset(),
    one_reading: set[int] | frozenset = frozenset(),
) -> dict:
    """A reading in the shape the workbench reviews: the gazette's own page numbers, each page's
    nodes in order, its running header kept as furniture, and the flags placed by word position
    (each unit's number, then its text, as the editor counts them)."""
    pages: dict[int, list[dict]] = {}
    for node in nodes:
        pages.setdefault(node["page"], []).append(node)
    out = []
    for number in sorted(pages):
        flags, position, page_nodes = [], 0, []
        if number in scanned:
            # The page is a picture; its text was laid over it by someone else's OCR.
            flags.append(
                {
                    "severity": "medium",
                    "kind": "borrowed_ocr",
                    "primary": "",
                    "checks": {},
                    "compare": True,
                    "tokens": [0, 0],
                }
            )
        elif number in one_reading:
            # The page is a picture our OCR read; no second reading has checked its words yet.
            flags.append(
                {
                    "severity": "medium",
                    "kind": "one_reading",
                    "primary": "",
                    "checks": {},
                    "compare": True,
                    "tokens": [0, 0],
                }
            )
        for node in pages[number]:
            marker = _tokens(node.get("marker"))
            words = (
                sum(_tokens(cell) for cell in table_cells(node)) + _tokens(node.get("caption"))
                if node["kind"] == "table"
                else _tokens(node["text"])
            )
            if node.get("differences"):
                # A scanned page: Document AI's words, the OCR layer's where it read otherwise. Accents
                # restored are listed apart (low); words read differently are what to check (medium).
                # Each difference: the word kept, the other reading's, and which reading that was.
                changed = [tuple(d) if len(d) == 3 else (*d, "OCR layer") for d in node["differences"]]
                accents = [d for d in changed if _fold(d[0]) == _fold(d[1])]
                # Words our OCR was unsure of and the second reading did not see, left out: mostly the
                # text of the other side of the sheet showing through, stamps, specks (low).
                dropped = [d for d in changed if not d[0] and d[2] == "OCR" and _fold(d[0]) != _fold(d[1])]
                worded = [d for d in changed if _fold(d[0]) != _fold(d[1]) and d not in dropped]
                for kind, severity, group in (
                    ("accents_restored", "low", accents),
                    ("unsure_words_dropped", "low", dropped),
                    ("reading_differs", "medium", worded),
                ):
                    if group:
                        others: dict[str, list[str]] = {}
                        for _, other, reader in group:
                            others.setdefault(reader, []).append(other or "∅")
                        node.setdefault("flags", []).append(
                            {
                                "severity": severity,
                                "kind": kind,
                                "primary": "; ".join(kept or "∅" for kept, _, _ in group)[:400],
                                "others": {
                                    reader: "; ".join(words)[:400] for reader, words in others.items()
                                },
                            }
                        )
            for flag in node.get("flags", []):
                if flag["kind"] == "not_aligned" and flag.get("missing"):
                    span = [position, position]
                else:
                    span = [position, position + max(marker, 1)]
                flags.append(
                    {
                        "severity": flag["severity"],
                        "kind": flag["kind"],
                        "primary": flag["primary"],
                        "checks": flag.get("others", {}),
                        "compare": True,
                        "tokens": span,
                        **({"missing": flag["missing"]} if flag.get("missing") else {}),
                    }
                )
            position += marker + words
            page_nodes.append(
                {
                    k: v
                    for k, v in node.items()
                    if k not in ("article", "division", "unusual", "flags", "lines", "differences")
                }
            )
        page_nodes = [
            {"kind": "furniture", "text": text, "page": number} for text in furniture_by_page.get(number, [])
        ] + page_nodes
        out.append(
            {
                "page": number,
                "nodes": page_nodes,
                "text": "\n".join(
                    " ".join(table_cells(n)) if n["kind"] == "table" else n["text"]
                    for n in page_nodes
                    if n["kind"] != "furniture"
                ),
                "tables": [],
                "furniture": furniture_by_page.get(number, []),
                "flags": flags,
                "checks": {},
                # Where each unit and each printed line sits on the page image (fractions of the
                # page), so the reviewer sees this language's column, from the text layer itself.
                **(
                    {
                        "regions": [
                            {
                                "text": " ".join(
                                    filter(
                                        None,
                                        [node.get("marker"), node.get("text") or " ".join(table_cells(node))],
                                    )
                                ),
                                "role": None,
                                "box": _box(
                                    [ln for ln in node["lines"] if ln["page"] == number], sizes[number]
                                ),
                            }
                            for node in pages[number]
                            if node.get("lines")
                        ],
                        "lines": [
                            {"text": ln["text"], "box": _box([ln], sizes[number])}
                            for node in pages[number]
                            for ln in node.get("lines", [])
                            if ln["page"] == number and not ln.get("table")
                        ],
                    }
                    if sizes and number in sizes
                    else {}
                ),
            }
        )
    counts = Counter(f["severity"] for page in out for f in page["flags"])
    return {
        "input_sha256": source_sha256,
        "primary": {"reader": "text-layer", "version": {"tool": "pdftotext -bbox-layout (poppler)"}},
        "checks": checks,
        "summary": {
            "pages": len(out),
            "flags": {level: counts.get(level, 0) for level in ("high", "medium", "low")},
            "restored_markers": 0,
            "missing_checks": [],
        },
        "pages": out,
    }


def kinds_count(found: list[dict]) -> dict:
    return dict(Counter(item["kind"] for item in found))


# How each kind of instrument is named in a citation, in each language.
CITED_AS = (
    "Organic Law",
    "Law",
    "Presidential Order",
    "Prime Minister's Order",
    "Ministerial Order",
    "Itegeko Ngenga",
    "Itegeko",
    "Iteka rya Perezida",
    "Iteka rya Minisitiri w’Intebe",
    "Iteka rya Minisitiri",
    "Loi organique",
    "Loi",
    "Arrêté présidentiel",
    "Arrêté du Premier Ministre",
    "Arrêté ministériel",
)


def _as_printed_apostrophe(name: str, printed: str) -> str:
    """A name in its cited capitals with the apostrophe the title prints: "Prime Minister’s Order"."""
    return "".join(printed[k] if c in "'’" else c for k, c in enumerate(name))


def sentence_case(title: str) -> str:
    """A capitalised printed title as a citation is written: "Organic Law n° 002/2018.OL of
    04/04/2018 establishing the Court of Appeal"; the number keeps its printed capitals."""
    if not title:
        return title
    # "N°", "Nº", "NO 12", "N o 82/03"; never the "NO" a word begins with ("NORMALISATION"), nor
    # Kinyarwanda's "NO" ("and": "GUKUMIRA NO GUHANA"), which no number follows (2026-11-16).
    number = re.search(r"\bN\s?(?:[°º]\.?\s*|O(?![A-Za-z])\.?\s*(?=\S*\d))(\S+)", title)
    sentence = title[0] + title[1:].lower()
    for name in CITED_AS:
        if sentence.lower().replace("’", "'").startswith(name.lower().replace("’", "'") + " "):
            sentence = _as_printed_apostrophe(name, sentence[: len(name)]) + sentence[len(name) :]
            break
    sentence = re.sub(
        r"\bn\s?(?:[°º]\.?\s*|o(?![a-zà-ÿ])\.?\s*(?=\S*\d))(\S+)",
        lambda m: "n° " + (number.group(1) if number else m.group(1)),
        sentence,
        count=1,
    )
    sentence = re.sub(
        r"\b(rwanda|republic|république|repubulika)\b", lambda m: m.group(1).capitalize(), sentence
    )
    # An acronym printed in brackets keeps its capitals: "(AMA)", "(RURA)", "(EAC)".
    acronyms = {
        m.group(1).lower(): m.group(1) for m in re.finditer(r"\(([A-Z]{2,8}(?:/[A-Z]{2,8})*)\)", title)
    }
    return re.sub(
        r"\(([a-z]{2,8}(?:/[a-z]{2,8})*)\)", lambda m: f"({acronyms.get(m.group(1), m.group(1))})", sentence
    )


# --- titles as each language cites them (2026-11-16) ----------------------------------------------------
#
# A title printed in capitals cannot say which of its words are names; the text under it can. A law's
# English text writes "adopted by the United Nations General Assembly, in New York", so its title is
# cited "… adopted by the United Nations General Assembly, in New York on 18 December 2002" rather
# than sentence_case's "… united nations general assembly, in new york on 18 december 2002". A treaty
# in English is cited in title case, as international instruments are; French and Kinyarwanda keep the
# sentence case their texts write, with the names those texts capitalise.

# Words a name's capitalised words may hold between them: "Convention against Torture", "Banque
# Nationale du Rwanda", "Banki Nkuru y'u Rwanda".
NAME_JOINS = frozenset(
    "of the and or for against on in to at by de des du d la le l et ou pour sur aux au "
    "wa ya y yo rya ry w z b u cya cy bya by za ka k rwa rw twa tw ba bw kwa kw".split()
)
_COORDINATING = frozenset({"and", "or", "et", "ou"})
# Words that open a name in a sentence but are not part of it: "the Minister", "la Commission".
NAME_OPENERS = frozenset(
    "the a an this that these those its his her their each any every all no such "
    "le la les l un une ce cet cette ces son sa ses leur leurs tout toute tous".split()
)
# A word, an elided "d'" or "l'" its own (so "d'Afrique" is two), a hyphened "Abaja-Ngwo" one.
_NAME_TOKEN = re.compile(r"[^\W_]+[’'](?=[^\W_])|[^\W_]+(?:-[^\W_]+)*[’']?")
_VALID_ROMAN = re.compile(r"M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})")
# Capitals that make a valid numeral but are words: "MIX", "DIX", "CIVIL" is none, "MI-" a prefix.
_NOT_NUMERALS = frozenset(
    {"MIX", "DIX", "MI", "DI", "LI", "MIL", "CID", "VIC", "MID", "DC", "CD", "MD", "CC", "CM"}
)
# A month in a date: "18 december 2002", "december 18, 2002" (never the "may" of "may be").
_MONTHS_EN = re.compile(
    r"(?<=\d )(january|february|march|april|may|june|july|august|september|october|november|december)\b"
    r"|\b(january|february|march|april|may|june|july|august|september|october|november|december)(?= \d)"
)

_APOSTROPHE = re.compile(r"[’']")
# Words a treaty's title keeps in lower case besides cited_names.SMALL: "Agreement between …".
_TREATY_SMALL = re.compile(
    r"(?<=\s)(Between|Against|Among|Amongst|Within|Without|Through|Concerning|Regarding|Via|As|But|Nor|Per)(?=\s)"
)


_TREATY_SMALL_MIXED = re.compile(
    r"((?<![-:(–—])\s)("
    + "|".join(word.capitalize() for word in sorted(cited_names.SMALL - {"de"}))
    + r")(?=\s)(?!\s+Hague\b)"
)


@cache
def _cited_by_number(name: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + _APOSTROPHE.sub("[’']", re.escape(name)) + r"(?=\s+n\s?[°º])", re.I)


@lru_cache(maxsize=8192)
def _named(key: str) -> re.Pattern:
    """A name's words in a title, in any case, either apostrophe."""
    return re.compile(r"(?<!\w)" + _APOSTROPHE.sub("[’']", re.escape(key)) + r"(?!\w)", re.I)


def _is_capitalised(token: str) -> bool:
    return token[:1].isupper() and not token.isupper()


def _is_acronym(token: str) -> bool:
    letters = token.replace("-", "")
    return len(letters) >= 2 and letters.isalpha() and letters.isupper()


def _close_name(run: list[str], runs: Counter, single: Counter) -> None:
    """Count the name a run of capitalised words makes, without the words that open or join it at its
    ends ("the Minister of" is "Minister"), and empty the run."""
    while run and run[-1].rstrip("’'").lower() in NAME_JOINS:
        run.pop()
    while run and run[0].rstrip("’'").lower() in NAME_OPENERS | NAME_JOINS:
        run.pop(0)
    if len(run) > 1:
        runs[tuple(run)] += 1
        # Each name a coordinating word joins counts too: "the Ministry of Trade and Industry" holds
        # "Ministry of Trade"; "Rwanda and Burundi" holds both.
        part: list[str] = []
        for word in [*run, "and"]:
            if word.rstrip("’'").lower() in _COORDINATING and part:
                while part and part[-1].rstrip("’'").lower() in NAME_JOINS:
                    part.pop()
                if 1 < len(part) < len(run):
                    runs[tuple(part)] += 1
                part = []
            elif part or word.rstrip("’'").lower() not in NAME_JOINS:
                part.append(word)
    elif run:
        single[run[0].rstrip("’'")] += 1
    run.clear()


def names_in(nodes: list[dict], language: str = "en") -> dict[str, str]:
    """The names a language version's own sentences write with capitals, by their words in lower case:
    each run of capitalised words a sentence carries past its first word ("United Nations General
    Assembly", "Banque Nationale du Rwanda"); a single word only where the text capitalises it twice or
    more and never writes it in lower case ("Kigali", "Minister"); and an acronym the text introduces
    in brackets ("(ICCROM)", "(NEPAD)"), for a word a sentence prints in capitals is as often a formula
    ("ADOPTE", "ARRÊTE") or a name ("KAGAME Paul")."""
    runs: Counter = Counter()
    single: Counter = Counter()
    acronyms: set[str] = set()
    lower: set[str] = set()
    for node in nodes:
        if node.get("kind") not in ("paragraph", "list_item") or not node.get("text"):
            continue
        tokens = list(_NAME_TOKEN.finditer(node["text"]))
        words = [t.group(0) for t in tokens]
        if not words or sum(map(_is_capitalised, words)) > 0.6 * len(words):
            continue  # a heading, a list of names or a title quoted in capitals: no sentence to read
        for word in words:
            if word[:1].islower():
                lower.add(word.rstrip("’'").lower())
        acronyms.update(re.findall(r"\(([A-Z]{2,10})\)", node["text"]))
        run: list[str] = []
        for k, token in enumerate(tokens):
            word = token.group(0)
            between = node["text"][tokens[k - 1].end() : token.start()] if k else "."
            starts = bool(re.search(r"[.:;!?°)•–—-]", between)) or not k
            if between.strip():  # punctuation ends a name
                _close_name(run, runs, single)
            if _is_acronym(word):
                _close_name(run, runs, single)
            elif _is_capitalised(word):
                if starts and not run:
                    continue  # a sentence's first word, capitalised for being first
                run.append(word)
            elif run and word.rstrip("’'").lower() in NAME_JOINS:
                run.append(word)
            else:
                _close_name(run, runs, single)
        _close_name(run, runs, single)
    names: dict[str, str] = {}
    for word, count in single.items():
        if count >= 2 and word.lower() not in lower:
            names[word.lower()] = word
    for word in sorted(acronyms):  # sorted: the same names in the same order whatever the hash seed
        if word.lower() not in lower:
            names[word.lower()] = word
    for run, _ in runs.most_common():
        words = list(run)
        if language == "rw":
            # A Kinyarwanda text capitalises the nouns of a title it quotes ("Imikorere by'Urwego rw'Igihugu"):
            # a name begins at a word it never writes in lower case.
            while len(words) > 1 and (
                words[0].lower() in lower or words[0].rstrip("’'").lower() in NAME_JOINS
            ):
                words.pop(0)
            if len(words) == 1:
                continue
        written = " ".join(words).replace("’ ", "’").replace("' ", "'").rstrip("’'")
        names.setdefault(written.lower(), written)
    return names


# A currency's code beside its amount, "(SDR 47,900,000)", "(USD4,045,000)", "(68.900.000 DTS)": sentence
# case wrote "sdr" and "dts" (2026-12-30: two of 20 approved titles). Codes the Gazette prints, no other word.
_CURRENCY = "USD|EUR|GBP|JPY|CNY|RMB|KRW|CHF|SAR|KWD|AED|XOF|XAF|SDR|DTS|RWF|FRW|UA|UC"
_AMOUNT_CODE = re.compile(
    rf"(?<![^\W_])(?:{_CURRENCY})(?=\s?\d)|(?:(?<=\d)|(?<=\d\s))(?:{_CURRENCY})(?![^\W_])", re.I
)
# The number of a loan or credit, "4674-RW".
_LETTERED_NUMBER = re.compile(r"(?<![\w/-])\d{3,}-[A-Z]{2,3}(?![\w-])")

# French capitals are printed without their accents ("ACCORD DE PRET SIGNE A KIGALI"). These words of a title
# exist in French only with them, so they are written so wherever the law's own text does not print them.
_ACCENTED = {
    word.translate(str.maketrans("àâçéèêëîïôûùü", "aaceeeeiiouuu")): word
    for word in (
        "décret présidentiel présidentielle ministériel ministérielle arrêté arrêtés complétant créant création "
        "république général générale généraux générales intérieur extérieur sécurité société sociétés propriété "
        "développement économique économiques coopération fédération européen européenne américain américains "
        "crédit prêt prêts février août décembre spécial spéciaux spéciale spéciales élection élections électoral "
        "électorale éducation énergie électricité santé vétérinaire pénal pénale procédure procédures judiciaire "
        "organisation légal légale législation règlement règlements réglementation intérêt intérêts bénéfice "
        "bénéfices impôt impôts douanière frontière frontières forêt forêts étranger étrangers étrangère "
        "étrangères département municipalité région régional régionale régionaux mémorandum médical médicale "
        "prévention répression réserve résolution révision véhicule véhicules télécommunications école écoles "
        "élèves étude études évaluation établissement établissements équipement matière matières période "
        "déterminant définissant établissant régissant être même modalités qualité activité activités autorité autorités "
        "collectivités identité indemnité indemnités université universités agréé agréés mines minières"
    ).split()
    if not word.isascii()
}


def _bare(word: str) -> str:
    """A word in lower case without its accents: "Signé" is "signe"."""
    split = unicodedata.normalize("NFD", _APOSTROPHE.sub("'", word.lower()))
    return "".join(c for c in split if not unicodedata.combining(c))


def _spellings(
    nodes: list[dict],
) -> tuple[dict[str, set[str]], dict[tuple[str, str, str], list[tuple[str, ...]]]]:
    """How a version's sentences spell their words: each word by itself, and each run of three."""
    words: dict[str, set[str]] = {}
    runs: dict[tuple[str, str, str], list[tuple[str, ...]]] = {}
    for node in nodes:
        if node.get("kind") not in ("paragraph", "list_item") or not node.get("text"):
            continue
        said = [t.group(0) for t in _NAME_TOKEN.finditer(node["text"])]
        if not said or sum(w.isupper() for w in said) > 0.4 * len(said):
            continue  # printed in capitals, as the title is
        for word in said:
            if not (len(word) > 1 and word.isupper()):
                words.setdefault(_bare(word), set()).add(word.lower())
        for three in zip(said, said[1:], said[2:], strict=False):
            runs.setdefault(tuple(map(_bare, three)), []).append(three)
    return words, runs


def as_text_spells(title: str, nodes: list[dict], language: str) -> str:
    """A title lowered from capitals, spelled as its own text spells the same words. A French word printed
    without its accents takes those its text prints: in the same three words where they are there ("signé à
    Kigali" for "signe a Kigali"), else where the text spells the word one way only, else as French does
    where it has one spelling (_ACCENTED). A word that could be two ("a", "à") is left where the text does not say. In every language a
    lone numeral or a word after a dash takes its capital from the same three words: "Gasenyi I - Nemba"."""
    words, runs = _spellings(list(nodes))
    tokens = list(_NAME_TOKEN.finditer(title))
    keys = [_bare(t.group(0)) for t in tokens]
    out, end = [], 0
    for k, token in enumerate(tokens):
        word = token.group(0)
        seen = {
            three[k - start]
            for start in range(max(0, k - 2), k + 1)
            for three in runs.get(tuple(keys[start : start + 3]), ())
            if not (len(three[k - start]) > 1 and three[k - start].isupper())
        }
        spelled = word
        if language == "fr" and word.isascii():
            lowered = {w.lower() for w in seen} or words.get(keys[k], set())
            if len(lowered) == 1 and not next(iter(lowered)).isascii():
                spelled = next(iter(lowered))
            else:  # not in the text, misprinted there without them too, or spelled there more than one way
                spelled = "-".join(_ACCENTED.get(part, part) for part in word.lower().split("-"))
            spelled = _APOSTROPHE.sub("'", spelled)
            if len(spelled) == len(word) and _bare(spelled) == keys[k] and "'" not in spelled:
                spelled = "".join(c.upper() if w.isupper() else c for c, w in zip(spelled, word, strict=True))
            else:
                spelled = word
        dashed = bool(re.search(r"[–—-]\s*$", title[end : token.start()])) and k > 0
        if len(seen) == 1 and (dashed or word == "i"):
            written = next(iter(seen))
            if written[:1].isupper():
                spelled = spelled[:1].upper() + spelled[1:]
        if word.isupper() and len(word) > 1 and len(seen) == 1:  # "Nairobi (KENYA)" is no acronym
            spelled = next(iter(seen))
        out += [title[end : token.start()], spelled]
        end = token.end()
    return "".join(out) + title[end:]


def cited_title(
    printed: str, names: dict[str, str], language: str, treaty: bool = False, nodes: list[dict] = ()
) -> str:
    """A title as it is cited, from the title as printed and the names its text writes (names_in): a
    treaty in English in title case; otherwise sentence case, its names, acronyms, Roman numerals and,
    in English, months written as the text and the language write them. With the text's own `nodes`, its
    words are spelled as the text spells them (as_text_spells)."""
    printed = clean_title(printed)
    if not printed:
        return printed
    if treaty and language == "en":
        title = cited_names.cited(printed)[0]
        title = _TREATY_SMALL.sub(lambda m: m.group(1).lower(), title)
        title = re.sub(r"\bCo-O", "Co-o", title)
        # An article after a small word is no initial: "the Right to a Flag" (cited keeps a lone capital).
        title = re.sub(r"(\s[a-z]+\s)(An?)(?=\s)", lambda m: m.group(1) + m.group(2).lower(), title)
        # A title printed in mixed case (an RLRC file's name or cover) keeps its capitals through cited:
        # "Agreement between The Government … And The Government", "Protocol On Marks within The
        # Framework Of The …". A small word inside it is lower case, but at the start, after a dash, colon
        # or bracket, and in "The Hague".
        title = _TREATY_SMALL_MIXED.sub(lambda m: m.group(1) + m.group(2).lower(), title)
        # The number sign as an English title writes it: "Convention Nº 155", "(Nº. 52)" are "No. 155",
        # "(No. 52)", as the ILO cites its conventions.
        title = re.sub(r"\bN\s?[º°]\.?\s*(?=\d)", "No. ", title)
        for key, written in names.items():
            if written.isupper():
                title = _named(key).sub(lambda _, w=written: w, title)
        return title
    title = as_text_spells(sentence_case(printed), nodes, language)
    folded = _APOSTROPHE.sub("'", title.lower())
    for key in sorted((k for k in names if _APOSTROPHE.sub("'", k) in folded), key=len, reverse=True):
        if key in ("bis", "ter"):
            continue  # part of a number: "n° 13 bis/2009"
        title = _named(key).sub(lambda _, w=names[key]: w, title)
    if language != "fr":  # another instrument cited by its number: "amending Law n° 066/2024"
        for name in CITED_AS:  # (French writes "modifiant la loi n° 066/2024")
            title = _cited_by_number(name).sub(lambda m, w=name: _as_printed_apostrophe(w, m.group(0)), title)
    if language == "en":
        title = _MONTHS_EN.sub(lambda m: m.group(0).capitalize(), title)
        title = re.sub(r"\barticle(?=\s+\d)", "Article", title)
    numerals = {
        word
        for word in re.findall(r"(?<![\w’'])[IVXLCDM]{2,}(?![\w’'])", printed)
        if _VALID_ROMAN.fullmatch(word) and word not in _NOT_NUMERALS
    }
    for word in sorted(numerals):
        title = re.sub(rf"(?<!\w){word}(?!\w)", word, title, flags=re.I)
    title = _AMOUNT_CODE.sub(lambda m: m.group(0).upper(), title)
    for number in _LETTERED_NUMBER.findall(printed):
        title = title.replace(number.lower(), number)
    return title[:1].upper() + title[1:]


# --- details read from the text ------------------------------------------------------------------------

MONTHS = {
    name: number
    for number, names in enumerate(
        [
            ("january", "janvier", "mutarama"),
            ("february", "février", "gashyantare"),
            ("march", "mars", "werurwe"),
            ("april", "avril", "mata"),
            ("may", "mai", "gicurasi"),
            ("june", "juin", "kamena"),
            ("july", "juillet", "nyakanga"),
            ("august", "août", "kanama"),
            ("september", "septembre", "nzeri"),
            ("october", "octobre", "ukwakira"),
            ("november", "novembre", "ugushyingo"),
            ("december", "décembre", "ukuboza"),
        ],
        1,
    )
    for name in names
}
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
SPOKEN_DATE = re.compile(
    rf"(?:(\d{{1,2}})\s*(?:st|nd|rd|th)?\s+({_MONTH})\s*,?\s*((?:19|20)\d\d)"
    rf"|({_MONTH})\s+(\d{{1,2}})\s*(?:st|nd|rd|th)?\s*,?\s*((?:19|20)\d\d))",
    re.I,
)
SITTING = {
    "deputies": re.compile(
        r"Chamber of Deputies,?\s+in its (?:plenary )?(?:session|sitting) of\s+(.{6,40}?\d{4})", re.I
    ),
    "senate": re.compile(r"\bSenate,?\s+in its (?:plenary )?(?:session|sitting) of\s+(.{6,40}?\d{4})", re.I),
}
# The date printed above the signatures, in each language and as typeset: "Kigali, on 22/01/2007",
# "Kigali, le 13/04/2018", "Kigali, kuwa 26/04/2007", "Kigali ku wa 27/02/2015", "Kigali on 30/03/2009",
# "Kigali, on27/7/2015". Without its comma it opens its line, so a preamble's "signed in Kigali on
# 12/05/2010" is never taken for it (2026-10-30: only "Kigali, on …" was read, 1,032 works unsigned).
KIGALI = re.compile(
    r"(?:Kigali\s*,\s*|^\s*(?:(?:Done\s+at|Fait\s+[àa]|Bikorewe\s+i)\s+)?Kigali\s+(?=on|le|ku))(?:on|le|kuwa|ku\s+wa)?\s*"
    r"(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*((?:19|20)\d\d)",
    re.I | re.M,
)
# Who adopted it, as the enacting words print it: "THE PARLIAMENT HAS ADOPTED AND WE SANCTION, PROMULGATE
# …", "THE TRANSITIONAL NATIONAL ASSEMBLY HAD ADOPTED AND WE SANCTION …" (in capitals, as printed).
ADOPTED_BY = re.compile(r"\b(?:THE\s+)?([A-Z]+(?:\s+[A-Z]+){0,4})\s+HA[SD]\s+ADOPTED\b")
# When a text commences, in each language (2026-10-30: only "… on the date of its publication" was read):
# "comes into force on the day of its publication", "entre en vigueur le jour de sa publication", "Iri
# teka ritangira gukurikizwa umunsi ryatangarijweho mu Igazeti"; or of its signature, "… ku munsi
# rishyiriweho umukono".
IN_FORCE_ON_PUBLICATION = re.compile(
    r"(?:comes|come|shall come|enters|shall enter) into force on the (?:date|day) of (?:its|their) publication"
    r"|entre(?:ra)? en vigueur (?:le jour|[àa] la date|au jour) de sa publication"
    r"|gukurikizwa\s+(?:ku\s+)?u?munsi\s+\w*tangarij[wy]e(?:ho)?",
    re.I,
)
IN_FORCE_ON_SIGNATURE = re.compile(
    r"(?:comes|come|shall come|enters|shall enter) into force on the (?:date|day) of (?:its|their) signature"
    r"|entre(?:ra)? en vigueur (?:le jour|[àa] la date|au jour) de sa signature"
    r"|gukurikizwa\s+(?:ku\s+)?u?munsi\s+\w*shyiriweho\s+umukono",
    re.I,
)
# --- what an instrument does to the earlier ones it names --------------------------------------------
# "Law nº 028/2023 of 19/05/2023 on … is repealed" repeals that law. "Article 44 of Law n° 66/2018 of
# 30/08/2018 … is repealed" and "Article 65 of Law nº 32/2016 … is amended as follows" amend it, and so
# does a title "… amending Law n° 66/2018 …". An order's preamble names the law it is made under:
# "Pursuant to Law n° 70/2019 …, especially in Articles 4 and 9;". Read in English, else in French,
# else in Kinyarwanda ("Itegeko nº 028/2023 ryo ku wa 19/05/2023 … rivanyweho").
CITED = re.compile(
    r"\b(Organic\s+Law|Decree[-\s]Law|Law|Presidential\s+Order|Prime\s+Minister[’']s\s+Order"
    r"|Ministerial\s+Order|Loi\s+organique|D[ée]cret[-\s]loi|Loi|Arr[êe]t[ée]\s+pr[ée]sidentiel"
    r"|Arr[êe]t[ée]\s+du\s+Premier\s+Ministre|Arr[êe]t[ée]\s+minist[ée]riel"
    r"|Itegeko\s+Ngenga|Itegeko[-\s]Teka|Itegeko|Iteka\s+rya\s+Perezida"
    r"|Iteka\s+rya\s+Minisitiri\s+w[’']\s?Intebe|Iteka\s+rya\s+Minis(?:i)?tiri)"
    r"\s+n\s?[°ºᵒo]\.?\s*(\d[\w./]*(?:\s*(?:bis|ter)\b)?(?:\s*/\s*[\w./]+)?)"
    # "of 19/05/2023", "du 26/07/2000", "ryo ku wa 19/05/2023", "ryo kuwa 26 Nyakanga 2000"
    r"\s+(?:of|du|ryo\s+ku\s?wa)\s+(?:\d{1,2}[/.]\d{1,2}[/.]\s?|\d{1,2}(?:er|st|nd|rd|th)?\s+[^\W\d_]+\s+)"
    r"((?:19|20)\d\d)\b",
    re.I,
)
CITED_KIND = {
    "organic law": "organic_law",
    "loi organique": "organic_law",
    "itegeko ngenga": "organic_law",
    "decree law": "decree_law",
    "decret loi": "decree_law",
    "itegeko teka": "decree_law",
    "law": "law",
    "loi": "law",
    "itegeko": "law",
    "presidential order": "presidential_order",
    "arrete presidentiel": "presidential_order",
    "iteka rya perezida": "presidential_order",
    "prime minister's order": "prime_ministers_order",
    "arrete du premier ministre": "prime_ministers_order",
    "iteka rya minisitiri w'intebe": "prime_ministers_order",
    "ministerial order": "ministerial_order",
    "arrete ministeriel": "ministerial_order",
    "iteka rya minisitiri": "ministerial_order",
    "iteka rya ministiri": "ministerial_order",
}
# What is done to the instrument named before it: "is repealed", "are hereby repealed", "is amended
# as follows", "est abrogée", "sont modifiés", "rivanyweho", "ihinduwe ku buryo bukurikira",
# "ryongewemo ingingo ya 8" (has an article added).
ACTION = re.compile(
    r"\b(?:is|are)\s+(?:hereby\s+)?(repealed|amended|modified|complemented|replaced)\b"
    r"|\b(?:est|sont)\s+(abrog|modifi|compl[ée]t|remplac)\w*"
    r"|\b(?:ri|i|zi|ry|y|z)?(vany?weho|hinduwe|ongewemo|ujujwe)\b",
    re.I,
)
# Where a sentence or an article's heading ends ("No. 5" and "n°." do not end one).
SUBJECT_START = re.compile(r"(?<![Nn][Oo°º])[.;:»”]\s+(?=[A-ZÀ-Ý«“\"])")
# The article a repealing sentence is in, its heading just before it: "Article 64: ", "Ingingo ya 75: ".
ARTICLE_HEADING = re.compile(r"\b(?:Article|Ingingo\s+ya)\s+\w+(?:\s+(?:bis|ter))?\s*:\s*$", re.I)
SENTENCE_END = re.compile(r"(?<![Nn][Oo°º])[.;](?=\s|$)")
_PART = (
    r"articles?|paragraphs?|sub-?paragraphs?|items?|points?|chapters?|sections?|annex(?:es)?|schedules?"
    r"|provisions?|alin[ée]as?|paragraphes?|chapitres?|annexes?|dispositions?"
    r"|ingingo|igika|ibika|umutwe|imitwe|icyiciro|umugereka|imigereka"
)
# A part of the instrument named after it: "Article 44 of", "Paragraph 2 of Article 5 of the",
# "L’article 44 de la", "Ingingo ya 44 y’".
PART_OF = re.compile(
    rf"\b(?:{_PART})\b[^.;]{{0,80}}?"
    r"(?:\b(?:of|de|du)\s+(?:the\s+|la\s+|l[’']\s?)?|\b(?:[yzw]|by|cy|ry|rw)[’']\s?)$",
    re.I,
)
# A further instrument acted on is named after a separator ("…, and Law n° …"); one named without
# is part of the previous one's title ("Order n° 5 … implementing Law n° 59/2011 …").
ANOTHER = re.compile(r"(?:,|;|\band\b|\bet\b|\bna\b|\bn[’'])\s*(?:the\s+|la\s+|l[’']\s?)?$", re.I)
# A law named only as what changed the one being acted on: "Law n° 5/2001, as amended by Law n° 9/2005".
CHANGED_BY = re.compile(r"\b(?:by|par)\s+(?:the\s+|la\s+|l[’']\s?)?$|\bn[’']\s?$", re.I)
TITLE_ENDS = re.compile(
    r",?\s+(?:as\s+(?:amended|modified|complemented)|telle?s?\s+que|nk[’']\s?uko\s+ry)"
    rf"|\s*(?:,|\band\b|\bet\b|\bn[’'])\s*(?=(?:the\s+|la\s+|l[’']\s?)?(?:{_PART})\b)"
    r"|,?\s+(?:and\s+)?(?:all|any)\s+(?:other\s+)?prior\b|,\s+(?:its|their)\s+other\b|,?\s+as\s+well\s+as\b"
    r"|,\s+confirmed\s+by\b|,?\s+(?:especially|sp[ée]cialement|cyane\s+cyane)\b",
    re.I,
)
# "Save Article 163 of Law n° 13/2009 …, its other provisions … are repealed": repealed but for a part.
SAVING = re.compile(
    r"\b(?:save|except|with\s+the\s+exception\s+of|sauf|hormis|[àa]\s+l[’']exception\s+de|uretse|keretse)\b",
    re.I,
)
ARTICLE_REF = re.compile(
    r"\b(?:articles?|ingingo(?:\s+ya)?)\s+(\d+(?:\s?(?:bis|ter|quater))?|one|premier|mbere)\b", re.I
)
AMENDING = re.compile(
    r"\b(?:amending|modifying|complementing|modifiant|compl[ée]tant|rihindura|ihindura|ryuzuza|ryunganira)\b",
    re.I,
)
REPEALING = re.compile(r"\b(?:repealing|abrogeant|rivanaho|ivanaho|rikuraho|ikuraho)\b", re.I)
# The law an instrument is made under, named first after "Pursuant to", "Vu", "Ashingiye ku".
MADE_UNDER = re.compile(
    r"\b(?:Pursuant\s+to|Based\s+on|Vu|Ashingiye\s+ku|Ishingiye\s+ku)\s+(?:the\s+|la\s+|le\s+|l[’']\s?)?",
    re.I,
)
# The articles it relies on: "especially in Articles 4, 9 and 13", "spécialement en ses articles 8,
# 9 et 10", "cyane cyane mu ngingo yaryo ya 23" (up to a paragraph: "igika cya 3" is not an article).
RELIED_ON = re.compile(
    r"(?:especially\s+in(?:\s+its)?|sp[ée]cialement\s+en\s+(?:son|ses)|cyane\s+cyane\s+mu)\s+"
    r"(?:articles?|ngingo)\s+([^;]*)",
    re.I,
)
NUMBERED = re.compile(r"\d+(?:\s?(?:bis|ter|quater)\b)?|\b(?:one|premier|mbere)\b", re.I)


def _plain_words(words: str) -> str:
    """'Arrêté  Présidentiel' -> 'arrete presidentiel', for CITED_KIND."""
    plain = unicodedata.normalize("NFKD", words.replace("’", "'")).encode("ascii", "ignore").decode()
    return " ".join(plain.lower().replace("-", " ").replace("' ", "'").split())


def number_key(number: str) -> str:
    """A number as compared: "043/2016" and "43/2016" alike, "53bis/2013" and "53 bis/2013" alike."""
    tokens = re.findall(r"\d+|[a-z]+", number.lower())
    return "-".join(t.lstrip("0") or "0" if t.isdigit() else t for t in tokens)


def _article(ref: str) -> str:
    """'One', 'premier' and 'mbere' are Article 1; '7 TER' is '7 ter'."""
    ref = " ".join(ref.lower().split())
    return "1" if ref in ("one", "premier", "mbere") else re.sub(r"(\d)(bis|ter|quater)", r"\1 \2", ref)


def _articles(refs: list[str]) -> str | None:
    """'Article 44' or 'Articles 43, 44 and 57' (the first ten, then how many more)."""
    refs = list(dict.fromkeys(refs))
    if not refs:
        return None
    if len(refs) == 1:
        return f"Article {refs[0]}"
    shown, more = refs[:10], len(refs) - 10
    if more > 0:
        return f"Articles {', '.join(shown)} and {more} more"
    return f"Articles {', '.join(shown[:-1])} and {shown[-1]}"


def _printed(text: str) -> str:
    """A citation as printed, its title cut where the sentence goes on to something else."""
    end = TITLE_ENDS.search(text)
    text = re.sub(r"\s+", " ", text[: end.start()] if end else text).strip(" ,;:")
    text = re.sub(r"\s+(?:and|et)$", "", text)
    return (text[:1].upper() + text[1:])[:300]


def _relied_on(clause: str) -> list[str]:
    """The articles a preamble says it relies on, up to the first paragraph it names."""
    found = RELIED_ON.search(clause)
    if not found:
        return []
    articles = re.split(
        r"\b(?:igika|ibika|paragraphs?|paragraphes?|alin[ée]as?|items?|points?)\b", found.group(1)
    )[0]
    return [_article(m.group(0)) for m in NUMBERED.finditer(articles)]


def cited(versions: dict[str, list[dict]], entry: dict) -> list[dict]:
    """The earlier instruments this one repeals or amends, and those it is made under, each by its
    citation as printed, with the kind, number and year it is found by and, where only some articles
    change or are relied on, which. An instrument it repeals comes with the provision that does, as
    printed ("words", with its article heading, of at most 400 characters), and the page it begins on."""
    language = next((code for code in ("en", "fr", "rw") if versions.get(code)), None)
    if language is None:
        return []
    own = (entry["kind"], number_key(entry["number"]))
    found: dict[tuple, dict] = {}

    def add(match, kind, target, refs=(), only_new=False, saved=False, provision=None):
        instrument = CITED_KIND.get(_plain_words(match.group(1)))
        number, year = match.group(2).rstrip("./"), match.group(3)
        # What it does to another instrument, and what it is made under, are kept apart.
        key = (instrument, number_key(number), year, kind == "made_under")
        if instrument is None or key[:2] == own or (only_new and key in found):
            return
        link = found.setdefault(
            key,
            {
                "kind": kind,
                "target": target,
                "instrument": instrument,
                "number": number,
                "year": year,
                "refs": [],
                "saved": [],
            },
        )
        if kind == "repeals":
            link["kind"] = "repeals"  # the whole instrument, though some sentence amends a part first
            if provision and "words" not in link:
                link |= provision
        link["saved" if saved else "refs"] += list(refs)

    lines = versions[language]
    text = " ".join(line["text"] for line in lines)
    begins = list(accumulate((len(line["text"]) + 1 for line in lines[:-1]), initial=0))

    def printed(start: int, end: int) -> dict | None:
        """The words of the text from ``start`` to ``end``, with the page they begin on."""
        words = " ".join(text[start:end].split())
        page = lines[bisect_right(begins, start) - 1].get("page")
        return {"words": words, **({"page": page} if page else {})} if len(words) <= 400 else None

    for action in ACTION.finditer(text):
        base = max(0, action.start() - 600)
        window = text[base : action.start()]
        starts = list(SUBJECT_START.finditer(window))
        subject = window[starts[-1].end() :] if starts else window
        provision = None
        if starts or not base:  # where its sentence begins, and the article heading before it
            begin = base + (starts[-1].end() if starts else 0)
            article = ARTICLE_HEADING.search(text, max(0, begin - 40), begin)
            stop = SENTENCE_END.search(text, action.end())
            provision = printed(article.start() if article else begin, stop.end() if stop else action.end())
        citations = list(CITED.finditer(subject))
        verb = next(v for v in action.groups() if v).lower()
        for i, match in enumerate(citations):
            before = subject[citations[i - 1].end() if i else 0 : match.start()]
            if CHANGED_BY.search(before):
                continue
            part = PART_OF.search(before)
            if i and not part and not ANOTHER.search(before):
                continue
            saved = bool(part and SAVING.search(before))
            if verb.startswith(("repeal", "abrog", "van")) and (saved or not part):
                kind = "repeals"
            elif part:
                kind = "amends"
            elif verb.startswith(("replac", "remplac")):
                continue  # "Law n° … is replaced by this Law": left for the reviewer
            else:
                kind = "amends"
            end = citations[i + 1].start() if i + 1 < len(citations) else len(subject)
            refs = [_article(m.group(1)) for m in ARTICLE_REF.finditer(before)] if part else []
            add(match, kind, _printed(subject[match.start() : end]), refs, saved=saved, provision=provision)
    # The preamble: the law it is made under, named straight after "Pursuant to".
    for basis in MADE_UNDER.finditer(text):
        match = CITED.match(text, basis.end())
        if match:
            clause = text[match.start() : match.start() + 600].split(";")[0]
            add(match, "made_under", _printed(clause), _relied_on(clause))
    # The title: "Law n° 027/2023 of 18/05/2023 amending the Law n° 66/2018 of 30/08/2018 …".
    heading = entry["versions"].get(language) or {}
    title = sentence_case(heading.get("title") or "")
    as_printed = " ".join((heading.get("title") or "").split())
    named = {"words": as_printed, **({"page": heading["pages"][0]} if heading.get("pages") else {})}
    named = named if len(as_printed) <= 400 else None
    citations = list(CITED.finditer(title))
    for i, match in enumerate(citations):
        before = title[citations[i - 1].end() if i else 0 : match.start()]
        kind = "repeals" if REPEALING.search(before) else "amends" if AMENDING.search(before) else None
        if kind:  # what the text says comes first: its citation is printed in full
            end = citations[i + 1].start() if i + 1 < len(citations) else len(title)
            add(match, kind, _printed(title[match.start() : end]), only_new=True, provision=named)
    out = []
    for link in found.values():
        refs, saved = link.pop("refs"), link.pop("saved")
        if link["kind"] in ("amends", "made_under"):
            note = _articles(refs)
        else:
            note = f"Except {_articles(saved)}" if saved else None
        out.append({**link, **({"note": note} if note else {})})
    return out


ADOPTED_IN = re.compile(r"adopted in (Ikinyarwanda|Kinyarwanda|English|French)", re.I)
# The offices under the signatures, in each language (2026-10-30: only English was read, so 1,084 French
# and Kinyarwanda texts had no signers): the President, the Prime Minister, the Minister of Justice who
# seals, any minister.
PRESIDENT = r"President of the Republic|Pr[ée]sident de la R[ée]publique|Perezida wa Repubulika"
PRIME = r"Prime Minister|Premier Ministre|Minisitiri w.\s?Intebe"
JUSTICE = r"Minister of Justice|Ministre de la Justice|Minisitiri w.\s?Ubutabera"
ARTICLE_OF = r"(?:(?:The|Le|La)\s+|L[’']\s*)"
ROLES = (
    ("promulgated", re.compile(rf"^{ARTICLE_OF}?(?:{PRESIDENT})$", re.I)),
    ("countersigned", re.compile(rf"^{ARTICLE_OF}?(?:{PRIME})$", re.I)),
    ("sealed", re.compile(rf"^{ARTICLE_OF}?(?:{JUSTICE})\b.*$", re.I)),
)
ANY_ROLE = re.compile(rf"^{ARTICLE_OF}?({PRESIDENT}|{PRIME}|Minister\b.*|Ministre\b.*|Minisitiri\b.*)$", re.I)
ENGLISH_ROLE = re.compile(r"^(?:The\s+)?(President of the Republic|Prime Minister|Minister\b.*)$", re.I)


# Which language a line of a signature block is in, where it says: an office, the sealing words, or the
# date's own words ("Kigali, on …", "Kigali, le …", "Kigali, ku wa …"). The date alone, "(sé)" and the
# names are every language's.
SIGNATURE_LANGUAGE = {
    "en": re.compile(
        r"^(?:The\s+)?(?:President of the Republic|Prime Minister|Minister\b)|^Seen and sealed|^Republic:?$"
        r"|^Kigali\s*,?\s*on\b",
        re.I,
    ),
    "fr": re.compile(
        r"^(?:(?:Le|La)\s+)?(?:Pr[ée]sident de la R[ée]publique|Premier Ministre|Ministre\b)|^Vu et scell"
        r"|^Kigali\s*,\s*le\b",
        re.I,
    ),
    "rw": re.compile(
        r"^(?:Perezida wa Repubulika|Minisitiri\b)|^Bibonywe kandi|^Kigali\s*,?\s*ku\s*wa", re.I
    ),
}


def signature_language(text: str) -> str | None:
    return next(
        (language for language, pattern in SIGNATURE_LANGUAGE.items() if pattern.match(text.strip())), None
    )


def office_language(text: str) -> str | None:
    """The language of an office or the sealing words; a date line, however worded, is every language's
    (one line may print all three: "Kigali, ku wa 08/06/2017 Kigali, on 08/06/2017 Kigali, le …")."""
    return None if KIGALI.match(text.strip()) else signature_language(text)


# A signer's name as printed under "(sé)": "KAGAME Paul", "Dr NGIRENTE Edouard", "Prof. SHYAKA
# Anastase", "Paul KAGAME", "MUREKEZI ANASTASE".
PERSON = re.compile(
    r"^(?:(?:Dr|Prof|Amb|Hon|Gen|Maj|Col|Lt|Rtd|Eng|Mr|Mrs|Ms|Me)\.?\s+)*"
    r"(?:(?:[A-ZÀ-Ý][A-ZÀ-Ý’'-]{1,}\s+){1,3}[A-ZÀ-Ý][a-zà-ÿ’'-]+(?:\s+[A-ZÀ-Ý][a-zà-ÿ’'-]+)?"
    r"|[A-ZÀ-Ý][a-zà-ÿ’'-]+\s+[A-ZÀ-Ý][A-ZÀ-Ý’'-]{2,}(?:\s+[A-ZÀ-Ý][A-ZÀ-Ý’'-]{2,})?"
    r"|[A-ZÀ-Ý][A-ZÀ-Ý’'-]{2,}(?:\s+[A-ZÀ-Ý][A-ZÀ-Ý’'-]{2,}){1,3})$"
)


def signature_line(text: str) -> bool:
    """A line of a signature block: the date, "(sé)", an office or the sealing words in any language, or
    a signer's name; never a heading or the text printed after the signatures."""
    text = text.strip()
    return bool(
        KIGALI.match(text)
        or SIGNED.match(text)
        or signature_language(text)
        or (
            len(text) <= 60
            and PERSON.match(text)
            and not TITLE_WORD["any"].match(text.split()[0].strip(".,:"))
        )
    )


def shared_signatures(lines: list[dict]) -> tuple[int, int] | None:
    """Where a version's lines take in a signature block printed once for every language (the last
    page's "Kigali, 19/04/2024", then each office in the three languages): (start, end) of its lines,
    from the date to the last signature line, on that page or the next; None where the block is this
    language's own or there is none. Whatever is printed after it (an agreement an order ratifies) is
    not the block's."""
    start = next((i for i, line in enumerate(lines) if KIGALI.match(line["text"].strip())), None)
    if start is None:
        return None
    end = start + 1
    while (
        end < len(lines)
        and lines[end]["page"] <= lines[start]["page"] + 1
        and signature_line(lines[end]["text"])
    ):
        end += 1
    languages = {office_language(line["text"]) for line in lines[start:end]} - {None}
    return (start, end) if len(languages) > 1 else None


def own_signatures(block: list[dict], language: str) -> list[dict]:
    """A shared signature block as one language's version prints it: the date, "(sé)" and the names,
    with this language's offices and sealing words."""
    return [line for line in block if office_language(line["text"]) in (None, language)]


def signed_here(lines: list[dict], language: str) -> bool:
    """Whether a version's own column carries its signatures: a "(sé)" among its last lines, or a
    signer's name over an office in its language (article text opening "Minister in charge of …" is
    neither)."""
    tail = [line["text"].strip() for line in lines[-40:]]
    return any(SIGNED.match(text) for text in tail) or any(
        PERSON.match(name) and office_language(office) == language
        for name, office in zip(tail, tail[1:], strict=False)
    )


def lend_signatures(
    lines: dict[str, list[dict]], spans: dict[str, list[int]], annexes: set[int] | frozenset = frozenset()
) -> None:
    """A signature block printed once for every language (2026-10-31: the whole last page went to the
    version whose column ran onto it, and the others ended before their signatures) goes to each
    version with its own language's offices; the version it was read in keeps what follows it. A
    version takes it only where it follows that version, on its last page or the next: one that ran on
    past its own end (a French text over the next instruments) never lends another's signatures pages
    away; signatures printed after the instrument's annexes (`annexes`, their pages) are its own.
    `lines` and `spans` (each version's [first, last] page) are changed in place."""
    shared = next(((lang, at) for lang in lines if (at := shared_signatures(lines[lang])) is not None), None)
    if not shared:
        return
    source, (at, end) = shared
    block = lines[source][at:end]
    for lang in lines:
        if lang == source:
            lines[lang] = lines[lang][:at] + own_signatures(block, lang) + lines[lang][end:]
        elif (
            not any(KIGALI.match(line["text"].strip()) for line in lines[lang])
            # A version signed in its own column, its date printed once for all.
            and not signed_here(lines[lang], lang)
            # Printed on its last page or the next, or after its annexes (`annexes`, their pages).
            and all(page in annexes for page in range(spans[lang][-1] + 1, block[0]["page"]))
        ):
            lines[lang] = lines[lang] + own_signatures(block, lang)
            spans[lang][-1] = max(spans[lang][-1], block[-1]["page"])


def one_office(block: list, text=lambda line: line):
    """An office printed in each language one under another (newer laws: "Perezida wa Repubulika",
    "President of the Republic", "Président de la République") read once, in English where printed."""
    out, k = [], 0
    while k < len(block):
        run = [block[k]]
        while ANY_ROLE.match(text(run[0])) and k + 1 < len(block) and ANY_ROLE.match(text(block[k + 1])):
            k += 1
            run.append(block[k])
        out.append(next((line for line in run if ENGLISH_ROLE.match(text(line))), run[0]))
        k += 1
    return out


SIGNED = re.compile(r"^\(s[ée]\)$", re.I)
NAME = re.compile(r"\b[A-ZÀ-Ý][A-ZÀ-Ý’'-]{2,}\b(?!\s+(?:OF|DE|YA)\b)")  # a surname in capitals


def spoken_date(text: str) -> str | None:
    """'04 December 2023', '5 June 2012', 'March 4 th , 2005' -> ISO date."""
    match = SPOKEN_DATE.search(text)
    if not match:
        return None
    if match.group(1):
        day, month, year = match.group(1), match.group(2), match.group(3)
    else:
        day, month, year = match.group(5), match.group(4), match.group(6)
    return f"{year}-{MONTHS[month.lower()]:02d}-{int(day):02d}"


# The Cabinet's step, as each language prints it: "After consideration and approval by the Cabinet, in
# its session of 09/09/2015", "… by Cabinet, meeting in its session of 12 November 2003", "Après examen
# et adoption par le Conseil des Ministres, en sa séance du 14/09/2018", "Amaze kubona icyemezo cy'Inama
# y'Abaminisitiri yo kuwa 20 Werurwe 2002" (2026-10-30: only the first, in English, was read).
CABINET = re.compile(
    r"(?:approval by (?:the )?Cabinet,?\s+(?:meeting\s+)?in its (?:session|meeting|sitting) of"
    r"|adoption par le Conseil des Ministres,?\s+en sa s[ée]ance du"
    r"|Inama\s+y.\s?Abaminisitiri,?\s+yo\s+ku\s*wa)"
    r"\s+((\d{1,2})\s*/\s*(\d{1,2})\s*/\s*((?:19|20)\d\d)|\d{1,2}\s+\w+\s+(?:19|20)\d\d)",
    re.I,
)
CABINET_WORD = re.compile(r"\bCabinet\b|Conseil des Ministres|Abaminisitiri", re.I)


def cabinet_date(found: re.Match) -> str | None:
    if found.group(2):
        return f"{found.group(4)}-{int(found.group(3)):02d}-{int(found.group(2)):02d}"
    return spoken_date(found.group(1))


# An RLRC cover's facts, as its English prints them.
COVER_ADOPTED = re.compile(r"Adopted (?:in|at) ([A-Z][\w’' -]+?),?\s+on\s+(.{4,40}?\d{4})", re.I)
COVER_RATIFIED = re.compile(
    r"Ratified by (?:the )?(Presidential Order|Prime Minister[’']s Order|Law|Ministerial Order)\s+n\s?[°ºo]\.?\s*(\S+)\s+of\s+(.{4,40}?\d{4})",
    re.I,
)
COVER_GAZETTE = re.compile(
    r"Official Gazette of the Republic of Rwanda\s+n\s?[°ºo]\.?\s*(special|\d+(?:\s*bis|\s*ter)?)\s+of\s+(.{4,40}?\d{4})",
    re.I,
)
COVER_TRANSLATED = re.compile(
    r"Translated into Kinyarwanda from (French|English)(?:\s+and\s+(French|English))?", re.I
)


def _ordinal_free(text: str) -> str:
    """'12 th June 2019' and '6th November 2019' as '12 June 2019'."""
    return re.sub(r"(\d)\s*(?:st|nd|rd|th)\b", r"\1", text)


def signers(lines: list[dict]) -> list[dict]:
    """Everyone who signed, in printed order, from the block after "Kigali, on …": each {name, role,
    page}. Older laws print the office before the name, newer ones after."""
    start = next((i for i, line in enumerate(lines) if KIGALI.search(line["text"])), None)
    if start is None:
        return []
    block = [
        line
        for line in lines[start + 1 :]
        if line["text"].strip()
        and not SIGNED.match(line["text"].strip())
        and not FURNITURE.match(line["text"].strip())
        and not re.match(
            r"^(Seen and sealed|Bibonywe kandi|Vu et scell)|^Republic:$", line["text"].strip(), re.I
        )
    ]
    block = one_office(block, lambda line: line["text"].strip())
    texts = [line["text"].strip() for line in block]
    first_role = next((i for i, t in enumerate(texts) if ANY_ROLE.match(t)), None)
    if first_role is None:
        return []
    name_first = any(NAME.search(t) for t in texts[:first_role])
    out: list[dict] = []
    for i, text in enumerate(texts):
        if not ANY_ROLE.match(text):
            continue
        step_by = -1 if name_first else 1
        j = i + step_by
        while 0 <= j < len(texts) and not NAME.search(texts[j]) and abs(j - i) <= 3:
            j += step_by
        if 0 <= j < len(texts) and NAME.search(texts[j]):
            person = {
                "name": texts[j],
                "role": re.sub(rf"^{ARTICLE_OF}", "", text, flags=re.I),
                "page": block[i].get("page"),
            }
            if not any(p["name"] == person["name"] for p in out):
                out.append(person)
    return out


def numbers_agree(first, second) -> bool:
    """'055/2024' printed and '055' in a file's name are one number; so are '01' and '1'."""

    def plain(value) -> str:
        # A file's name writes "57-2008" and "002-16.10-TC" for the printed "57/2008" and "002/16.10/TC".
        text = re.sub(r"\s+", "", str(value or "")).casefold().replace("°", "").replace("º", "")
        return re.sub(r"[-.]", "/", text)

    a, b = plain(first), plain(second)
    return a == b or (a.split("/")[0].lstrip("0") or "0") == (b.split("/")[0].lstrip("0") or "0")


def signatories(lines: list[str]) -> dict[str, str]:
    """Who signed, from the block after "Kigali, on …": the President, the Prime Minister and the
    Minister of Justice who seals. Older laws print the office before the name, newer ones after."""
    start = next((i for i, text in enumerate(lines) if KIGALI.search(text)), None)
    if start is None:
        return {}
    block = [
        t.strip()
        for t in lines[start + 1 :]
        if t.strip()
        and not SIGNED.match(t.strip())
        and not FURNITURE.match(t.strip())
        and not re.match(r"^(Seen and sealed|Bibonywe kandi|Vu et scell)|^Republic:$", t.strip(), re.I)
    ]
    block = one_office(block)
    first_role = next((i for i, t in enumerate(block) if ANY_ROLE.match(t)), None)
    if first_role is None:
        return {}
    name_first = any(NAME.search(t) for t in block[:first_role])
    found: dict[str, str] = {}
    for i, text in enumerate(block):
        if not ANY_ROLE.match(text):
            continue
        # The nearest name, passing over the office printed in the other two languages.
        step_by = -1 if name_first else 1
        j = i + step_by
        while 0 <= j < len(block) and not NAME.search(block[j]) and abs(j - i) <= 3:
            j += step_by
        if not 0 <= j < len(block) or not NAME.search(block[j]) or ANY_ROLE.match(block[j]):
            continue
        role = re.sub(rf"^{ARTICLE_OF}", "", text, flags=re.I)
        for step, pattern in ROLES:
            if pattern.match(text) and step not in found:
                found[step] = f"{block[j]}, {role}"
    return found


def stated(paragraphs: list[dict], pattern: re.Pattern, stops: tuple[str, ...] = (". ",)) -> dict | None:
    """Where the text states something: the page of the paragraph that says it and the sentence that
    does, as printed (a paragraph may run on into the signatures); with ``stops`` (". ", "; "), the clause
    of a preamble that does. None when no paragraph says it in a sentence of at most 400 characters."""
    for node in paragraphs:
        words = " ".join(node["text"].split())
        found = pattern.search(words)
        if not found:
            continue
        start = max(words.rfind(stop, 0, found.start()) for stop in stops) + 1
        ends = [end for end in (words.find(stop, found.end()) for stop in stops) if end >= 0]
        sentence = words[start : min(ends) + 1 if ends else None].strip()
        return {"page": node["page"], "evidence": sentence} if len(sentence) <= 400 else None
    return None


GAZETTE = "Official Gazette of the Republic of Rwanda"


@cache
def gazette_publisher() -> str | None:
    """The Gazette's publisher as Rwanda's reviewed jurisdiction profile names it (schema/jurisdictions.json),
    never typed here a second time."""
    profile = registry()["rw"]
    return next((g.publisher for g in profile.gazettes if g.name == GAZETTE), None)


# The record's family for each kind the reader names (schema.record.FAMILIES); the orders and decrees are
# executive instruments. Before 2026-10-29 every kind but a law was filed as one.
FAMILY = {
    "constitution": "constitution",
    "law": "legislation",
    "organic_law": "legislation",
    "decree_law": "legislation",
    "ordinance": "legislation",
    "regulations": "subsidiary_legislation",
    "practice_direction": "subsidiary_legislation",
    "agreement": "treaty",
    "treaty": "treaty",
    "convention": "treaty",
    "protocol": "treaty",
    "charter": "treaty",
    "other": "official_document",
}


# The word a printed title opens with, in each language: where a file's first heading also carries a
# masthead, a logo's words, the band above it or the other languages' titles ("N° 16 15 REPUBLIQUE
# RWANDAISE A. — LOIS. … LOI N° 35/90 DU 22 JUIN 1990 PORTANT …", "Kingdom of the Netherlands AIR
# SERVICES AGREEMENT BETWEEN …", "AMASEZERANO … CONVENTION ON PSYCHOTROPIC SUBSTANCES CONVENTION SUR …").
TITLE_WORDS = {
    "en": r"LAW|ORDINANCE|DECREE|ORDER|CONVENTION|AGREEMENT|PROTOCOL|TREATY|CHARTER|STATUTES|MEMORANDUM|"
    r"INSTRUCTIONS?|REGULATIONS?",
    "fr": r"LOI|ORDONNANCE|D[ÉE]CRET|ARR[ÊE]T[ÉE]|CONVENTION|ACCORD|PROTOCOLE|TRAIT[ÉE]|CHARTE|STATUTS|"
    r"R[ÈE]GLEMENT|INSTRUCTIONS?",
    "rw": r"ITEGEKO|ITEKA|AMASEZERANO|AMABWIRIZA|AMATEKA",
}
TITLE_WORD = {
    language: re.compile(rf"(?:{words})", re.I)
    for language, words in {**TITLE_WORDS, "any": "|".join(TITLE_WORDS.values())}.items()
}


def _capital_word(word: str) -> bool:
    letters = [c for c in word if c.isalpha()]
    return len(letters) <= 1 or sum(c.isupper() for c in letters) >= 0.8 * len(letters)


def _kind_word(word: str, language: str = "any") -> bool:
    return bool(TITLE_WORD[language].fullmatch(word.strip(".,:;—-'’")))


def title_from_heading(text: str, language: str = "any") -> str | None:
    """A title from a first heading: from the word it opens with in this language (and, where no other
    title comes before it, the capitals before that word, as "AIR SERVICES AGREEMENT"), to where it
    ends: the capitals running out, a full stop, or its kind word printed again in another language."""
    words = " ".join(text.split()).split(" ")
    start = next((k for k, w in enumerate(words) if _kind_word(w, language)), None)
    if start is None and language != "any":
        start = next((k for k, w in enumerate(words) if _kind_word(w)), None)
    if start is None:
        return None
    kind = words[start].strip(".,:;—-'’").upper()
    capitals = _capital_word(words[start])
    if capitals and not any(_kind_word(w) for w in words[:start]):
        while (
            start > 0
            and _capital_word(words[start - 1])
            and any(c.isalpha() for c in words[start - 1])
            and not words[start - 1].endswith((".", "—", ":"))
        ):
            start -= 1
    out: list[str] = []
    for word in words[start:]:
        if out and capitals and not _capital_word(word):
            break
        if len(out) > 2 and word.strip(".,:;—-'’").upper() == kind:
            break
        out.append(word)
        # A full stop ends it, but not a number's ("1.", "n°.") unless it is the year's.
        if (
            word.endswith(".")
            and len(out) > 3
            and not re.fullmatch(r"(?:\d{1,3}|n[°o]?|art|no)\.", word, re.I)
        ):
            break
    title = " ".join(out).strip(" .,;:—-")
    return title if len(title) >= 12 else None


# A contents line's dot leaders and page number: "(DUHAMIC – ADRI) » ………………… 30".
LEADERS_TO_PAGE = re.compile(r"\s*(?:…{2,}|\.{4,}|(?:\.\s){3,}).*$")


def clean_title(text: str) -> str:
    """A title without a contents line's dot leaders and what follows them."""
    return LEADERS_TO_PAGE.sub("", " ".join((text or "").split())).strip(" -–—")


def is_title(text: str) -> bool:
    """Whether a title reads as one: it begins with a word, and is more than a fragment."""
    return bool(re.match(r"^[^\W_]", text or "")) and len(text) >= 12


# A United Nations resolution printed over two lines, its session's numeral over the first and its
# number over the second: "XX. RESOLUTION ADOPTED BY THE GENERAL ASSEMBLY" / "2101. AMENDMENT TO
# ARTICLE 109 OF THE CHARTER OF THE UNITED NATIONS".
_SESSION_RESOLUTION = re.compile(r"^([IVXLC]{1,6})\.\s+((?:R[ÉE]SOLUTION|UMWANZURO)\b.*)$", re.I)
_NUMBERED_SUBJECT = re.compile(r"^(\d{2,5})\.\s+(\S.*)$")


def _resolution_title(nodes: list[dict], at: int) -> str | None:
    """The two lines of a resolution's title as one, cited as the UN cites it: "RESOLUTION 2101 (XX)
    ADOPTED BY THE GENERAL ASSEMBLY: AMENDMENT TO ARTICLE 109 …". Before 2026-11-18 English and French
    took the first line ("XX. Resolution adopted by the General Assembly") and Kinyarwanda the second."""
    pairs = [(at, at + 1), (at - 1, at)]
    for first, second in pairs:
        if first < 0 or second >= len(nodes):
            continue
        session = _SESSION_RESOLUTION.match(nodes[first]["text"].strip())
        numbered = _NUMBERED_SUBJECT.match(nodes[second]["text"].strip())
        if session and numbered:
            word, _, rest = session.group(2).partition(" ")
            adopted = f" {rest}" if rest else ""
            return f"{word} {numbered.group(1)} ({session.group(1)}){adopted}: {numbered.group(2)}"
    return None


def printed_title(
    versions: dict[str, list[dict]], languages: tuple[str, ...] = ("en", "fr", "rw")
) -> tuple[str, int | None] | None:
    """A text's own title, where its heading was not recognised (an RLRC copy of an older text, titled
    from the file's name until 2026-10-30): its cover's title in English, else French, else
    Kinyarwanda (or the `languages` given); else its first heading's, as title_from_heading reads it.
    With its page."""
    for language in languages:
        cover = [line for line in versions.get(language, []) if line.get("cover")]
        nodes = structure(cover, language) if cover else []
        at = next((k for k, n in enumerate(nodes) if n["kind"] == "heading"), None)
        if at is not None:
            return _resolution_title(nodes, at) or nodes[at]["text"], nodes[at]["page"]
    for language in languages:
        lines = [line for line in versions.get(language, [])[:80] if not line.get("cover")]
        first = (
            next((n for n in structure(lines, language) if n["kind"] == "heading"), None) if lines else None
        )
        found = title_from_heading(first["text"], language) if first else None
        if found:
            return found, first["page"]
    return None


# Who issues an order, as its opening names the office: "The Minister of Health,", "The Prime Minister,",
# "We, KAGAME Paul, President of the Republic;", "Le Ministre de la Justice,", "Nous, HABYARIMANA
# Juvénal, Président de la République,", "Minisitiri w'Ubuzima,", "Le Gouverneur Général," (2026-10-30:
# read only from the signatures, which 2,572 works' readers did not find).
ISSUER = {
    "en": re.compile(
        r"^(?:We,\s+[^,;]{3,60},\s+)?(?:The\s+)?(President of the Republic|Prime Minister|"
        r"Minister\s+(?:of|for|in)\s+[^,;:]{3,120}|Governor[- ]General)\s*[,;:]",
        re.I,
    ),
    "fr": re.compile(
        r"^(?:Nous,\s+[^,;]{3,60},\s+)?(?:Le\s+|La\s+)?(Pr[ée]sident de la R[ée]publique|Premier Ministre|"
        r"Ministre\s+(?:de|des|du|d[’'])\s*[^,;:]{3,120}|(?:Vice-)?Gouverneur[- ]G[ée]n[ée]ral)\s*[,;:]",
        re.I,
    ),
    "rw": re.compile(
        r"^(?:Twebwe,\s+[^,;]{3,60},\s+)?(Perezida wa Repubulika|Minisitiri w.\s?Intebe|"
        r"Minisitiri\s+w.\s?[^,;:]{3,120})\s*[,;:]",
        re.I,
    ),
}


# A regulator, a board or a bank that issues its own instruments, its opening a line of its name alone:
# "The Regulatory Board;" (RURA), "The National Bank of Rwanda,", "Le Conseil de Régulation ;", "Inama
# Ngenzuramikorere;" (2026-11-01: none was read, and their regulations had no issuer or maker).
BODY_ISSUER = {
    "en": re.compile(
        r"^(?:The\s+)?((?:[A-Z][\w’'-]*\s+){0,5}(?:Board|Council|Bank|Authority|Commission|Committee)"
        r"(?:\s+of\s+[^,;:]{3,60})?)\s*[,;:]?$"
    ),
    "fr": re.compile(
        r"^(?:Le|La|L[’'])\s*((?:Conseil|Banque|Autorit[ée]|Commission|Comit[ée])\b[^,;:]{0,70})\s*[,;:]?$"
    ),
    "rw": re.compile(r"^((?:Inama|Banki|Ikigo|Urwego|Komisiyo)\b[^,;:]{0,70})\s*[,;:]?$"),
}


def issuer(versions: dict[str, list[dict]]) -> dict | None:
    """The office an order's opening names, in English, else French, else Kinyarwanda: {value, page,
    words}, from the paragraphs before its first article; or the body a regulation's opening names in a
    paragraph of its own."""
    for language in ("en", "fr", "rw"):
        pattern = ISSUER[language]
        for node in versions_nodes(versions.get(language, [])[:600], language):
            if node["kind"] == "heading" and node.get("article"):
                break  # its opening is before its first article, however long its contents list
            if node["kind"] != "paragraph":
                continue
            words = " ".join(node["text"].split())
            found = pattern.match(words) or (BODY_ISSUER[language].match(words) if len(words) <= 90 else None)
            if found:
                return {"value": found.group(1).strip(), "page": node["page"], "words": found.group(0)}
    return None


def suggest(versions: dict[str, list[dict]], entry: dict, issue: dict) -> tuple[dict, dict, dict, dict]:
    """Details of the record read from the instrument as printed: its title, number and dates, who
    adopted it and the sittings that did, who promulgated, countersigned and sealed it, the date it was
    promulgated, and where it was published; the reviewer confirms each against the page.

    And apart from them, each with the words that state it and their page, a suggestion until a reviewer
    chooses it (owner decision 2026-10-21), the record's own fields left empty:
    - the legal facts the text suggests: when it came into force, and what each language version is
      worth as law from the language it was adopted in;
    - what is inferred, not printed for its step: the dates it was countersigned and sealed, for the
      Gazette prints one date above the three signatures ("Kigali, on 19/09/2019"); and, for a law
      whose preamble names only the Chamber of Deputies' sitting, that the Senate did not sit on it."""
    english = [line["text"] for line in versions.get("en", [])]
    text = " ".join(english)
    paragraphs = [n for n in versions_nodes(versions.get("en", [])) if n["kind"] == "paragraph"]
    # Where it states when it commences: in English, else in French, else in Kinyarwanda (a text
    # printed in one or two of them).
    worded = paragraphs + [
        n
        for language in ("fr", "rw")
        if language in versions
        for n in versions_nodes(versions[language], language)
        if n["kind"] == "paragraph"
    ]
    values: dict = {
        "identity.type": entry["kind"],
        "identity.family": FAMILY.get(entry["kind"], "executive_instrument"),
    }
    # The words and page each value is read from, shown beside it to the reviewer (2026-10-29: every
    # value; before, only the legal facts carried theirs).
    evidence: dict = {}

    def said(key: str, value, page, words: str) -> None:
        evidence[key] = {"value": value, "page": page, "evidence": " ".join(str(words).split())[:300]}

    heading = entry["versions"].get("en", next(iter(entry["versions"].values())))
    title = heading["title"]
    heading_page = (heading.get("pages") or [None])[0]
    cover = [line for line in versions.get("en", []) if line.get("cover")]
    if entry.get("title_from_listing"):
        # The text's own title as printed, before the file's name: its cover's, else its first heading's.
        found = printed_title(versions)
        if found:
            title, heading_page = found
    if title:
        # Cited with the names its text writes, a treaty in English in title case; the full title as
        # printed (2026-11-16: every word but the first was lowered, names included).
        language = "en" if "en" in entry["versions"] else next(iter(entry["versions"]))
        own = versions_nodes(versions.get(language, []), language)
        treaty = values["identity.family"] == "treaty"
        values["identity.title"] = cited_title(title, names_in(own, language), language, treaty, own)
        values["identity.citation"] = values["identity.title"]
        values["identity.full_title"] = clean_title(title)
        for key in ("identity.title", "identity.full_title", "identity.citation"):
            said(key, values[key], heading_page, title)
    if entry["number"] != "constitution" and not entry.get("number_made"):
        values["identity.number.value"] = entry["number"]
        said("identity.number.value", entry["number"], heading_page, title)
        printed = {
            "law": "Law",
            "organic_law": "Organic Law",
            "presidential_order": "Presidential Order",
            "prime_ministers_order": "Prime Minister's Order",
            "ministerial_order": "Ministerial Order",
        }
        if entry["kind"] in printed:
            values["identity.number.printed"] = f"{printed[entry['kind']]} n° {entry['number']}"
    if entry.get("date"):
        values["identity.year"] = entry["date"][:4]
        said("identity.year", values["identity.year"], heading_page, title)
    elif title:
        # No date in its heading: the year its title or number prints ("Regulation n° 13/2011 on …",
        # "Ordonnance … du 19 novembre 1954"; 978 works had none on 2026-10-30).
        year = re.search(r"\b(1[89]\d\d|20\d\d)\b", title) or re.search(
            r"/((?:19|20)\d\d)\b", str(entry.get("number") or "") if not entry.get("number_made") else ""
        )
        if year:
            values["identity.year"] = year.group(1)
            said("identity.year", year.group(1), heading_page, title)
    adopted_by = ADOPTED_BY.search(text)
    if adopted_by and entry["kind"] in ("law", "organic_law", "constitution"):
        values["issued_by"] = adopted_by.group(1).title()  # "Parliament", "Transitional National Assembly"
    inferred: dict = {}
    for step, pattern in SITTING.items():
        match = pattern.search(text)
        if match and spoken_date(match.group(1)):
            values[f"step:adopted:{step}.date"] = spoken_date(match.group(1))
    sittings = {step for step in SITTING if f"step:adopted:{step}.date" in values}
    if entry["kind"] == "law" and sittings == {"deputies"}:
        # A law whose preamble names only the Chamber of Deputies' sitting: the Senate did not sit on it.
        deputies = stated(paragraphs, SITTING["deputies"], stops=(". ", "; "))
        if deputies:
            inferred["step:adopted:senate.date"] = {"absent": "not_applicable", **deputies}
    every = [line for language in ("en", "fr", "rw") for line in versions.get(language, [])]
    family = values["identity.family"]
    order = family == "executive_instrument" and entry["kind"] not in ("instructions",)
    by_events = family in ("subsidiary_legislation",) or entry["kind"] == "instructions"
    signed = next((line for line in every if KIGALI.search(line["text"])), None)
    if signed:
        found = KIGALI.search(signed["text"])
        when = f"{found.group(3)}-{int(found.group(2)):02d}-{int(found.group(1)):02d}"
        # The one who signs first signs under the date: a law is promulgated, an order signed, an
        # instruction or regulation signed or made (2026-10-29: an order's date was filed as promulgated).
        key = (
            "event:signed.date"
            if entry["kind"] == "instructions"
            else "event:made.date"
            if by_events
            else "step:signed.date"
            if order
            else "step:promulgated.date"
        )
        values[key] = when
        said(key, when, signed.get("page"), found.group(0))
        kigali = {"value": when, "page": signed.get("page"), "evidence": found.group(0)}
        if not by_events:
            for step in ("countersigned", "sealed"):  # the other signatures carry no date of their own
                inferred[f"step:{step}.date"] = dict(kigali)
    # The Cabinet's approval: in English, else in French, else in Kinyarwanda.
    cabinet_found, cabinet = None, None
    for language in ("en", "fr", "rw"):
        joined = " ".join(" ".join(line["text"].split()) for line in versions.get(language, []))
        cabinet_found = CABINET.search(joined)
        if cabinet_found:
            cabinet = next((line for line in versions[language] if CABINET_WORD.search(line["text"])), None)
            break
    when = cabinet_date(cabinet_found) if cabinet_found and order else None
    if when:
        values["step:approved:cabinet.date"] = when
        said("step:approved:cabinet.date", when, (cabinet or {}).get("page"), cabinet_found.group(0))
    people = signers(versions.get("en", [])) or next(
        (found for found in (signers(versions.get(k, [])) for k in versions) if found), []
    )
    if order or by_events:
        if people:
            first = people[0]
            values["profile.signed_by"] = first["name"]
            said("profile.signed_by", first["name"], first["page"], f"{first['name']}, {first['role']}")
            authority = (
                "profile.maker" if by_events and entry["kind"] != "instructions" else "profile.authority"
            )
            values[authority] = first["role"]
            values["issued_by"] = first["role"]
            said(authority, first["role"], first["page"], first["role"])
            said("issued_by", first["role"], first["page"], first["role"])
            if order:
                values["step:signed.person"] = f"{first['name']}, {first['role']}"
                justice = [p for p in people[1:] if re.match(JUSTICE, p["role"], re.I)]
                others = [p for p in people[1:] if p not in justice]
                if others:
                    values["profile.countersigned_by"] = [f"{p['name']}, {p['role']}" for p in others]
                    values["step:countersigned.person"] = values["profile.countersigned_by"][0]
                if justice:
                    values["step:sealed.person"] = f"{justice[0]['name']}, {justice[0]['role']}"
    else:
        for language in ("en", *[k for k in versions if k != "en"]):
            for step, person in signatories([line["text"] for line in versions.get(language, [])]).items():
                values.setdefault(f"step:{step}.person", person)
    if values["identity.family"] == "subsidiary_legislation":
        # The law it is made under, as its preamble prints it ("Pursuant to Law Nº09/2013 of 01/03/2013
        # establishing …"): a citation printed, filled in with its words (2026-11-01: 321 regulations
        # had none), the link it makes kept apart as a suggestion (relations).
        under, page, words = [], None, ""
        for node in worded:
            text = " ".join(node["text"].split())
            for basis in MADE_UNDER.finditer(text):
                cited = CITED.match(text, basis.end())
                if cited:
                    clause = shortened(text[cited.start() :].split(";")[0], 300)
                    if clause not in under:
                        under.append(clause)
                        page, words = page or node["page"], words or text[basis.start() : basis.start() + 300]
            if under and node["kind"] == "paragraph" and not MADE_UNDER.search(text):
                break
        if under:
            values["profile.made_under"] = under[:5]
            said("profile.made_under", values["profile.made_under"], page, words)
    if "issued_by" not in values and entry["kind"] not in ("law", "organic_law", "constitution"):
        # No signatures read: the office its opening names, as printed.
        opening = issuer(versions)
        if opening:
            values["issued_by"] = opening["value"]
            said("issued_by", opening["value"], opening["page"], opening["words"])
            if order or by_events:
                authority = (
                    "profile.maker" if by_events and entry["kind"] != "instructions" else "profile.authority"
                )
                values.setdefault(authority, opening["value"])
                said(authority, values[authority], opening["page"], opening["words"])
    # An RLRC cover's own facts: where and when it was adopted, the order ratifying it, its Gazette, and
    # which of its languages is a translation.
    cover_text = " ".join(" ".join(line["text"].split()) for line in cover)
    cover_page = cover[0].get("page") if cover else None
    adopted_cover = COVER_ADOPTED.search(cover_text)
    if adopted_cover:
        place, when = adopted_cover.group(1).strip(), spoken_date(_ordinal_free(adopted_cover.group(2)))
        values["profile.adopted_at"] = place
        said("profile.adopted_at", place, cover_page, adopted_cover.group(0))
        if when:
            values["event:adopted.date"] = when
            said("event:adopted.date", when, cover_page, adopted_cover.group(0))
            values.setdefault("identity.year", when[:4])
            said("identity.year", values["identity.year"], cover_page, adopted_cover.group(0))
    ratified = COVER_RATIFIED.search(cover_text)
    if ratified and family == "treaty":
        when = spoken_date(_ordinal_free(ratified.group(3)))
        row = {"party": "Rwanda", **({"ratified": when} if when else {})}
        values["profile.parties"] = [row]
        said("profile.parties", [row], cover_page, ratified.group(0))
    gazette_cover = COVER_GAZETTE.search(cover_text)
    if gazette_cover:
        number = gazette_cover.group(1).strip().title()
        when = spoken_date(_ordinal_free(gazette_cover.group(2)))
        issue = {**issue, "number": number, **({"date": when} if when else {})}
        said("publication.number", number, cover_page, gazette_cover.group(0))
        if when:
            said("publication.date", when, cover_page, gazette_cover.group(0))
    translated = COVER_TRANSLATED.search(cover_text)
    legal: dict = {}
    # A text whose steps are events (a regulation made, an instruction signed) commences as an event.
    commenced = "event:commenced.date" if by_events else "step:commenced.date"
    if issue.get("date"):
        published = "event:published.date" if by_events else "step:published.date"
        values[published] = issue["date"]
        values["publication.date"] = issue["date"]
        if "publication.date" not in evidence:
            said("publication.date", issue["date"], None, f"the issue: {issue.get('name') or ''}".strip())
        said(
            published,
            issue["date"],
            evidence["publication.date"]["page"],
            evidence["publication.date"]["evidence"],
        )
        in_force = stated(worded, IN_FORCE_ON_PUBLICATION)
        if in_force:
            legal[commenced] = {"value": issue["date"], **in_force}
            if values["identity.family"] in ("legislation", "constitution"):
                legal["profile.commencement"] = {"value": "on_publication", **in_force}
    # A text that comes into force on the day it is signed commences on the date above its signatures.
    signed_on = next(
        (
            values[key]
            for key in ("step:signed.date", "step:promulgated.date", "event:signed.date", "event:made.date")
            if key in values
        ),
        None,
    )
    on_signature = stated(worded, IN_FORCE_ON_SIGNATURE) if signed_on else None
    if on_signature and commenced not in legal:
        legal[commenced] = {"value": signed_on, **on_signature}
    values["publication.kind"] = "gazette"
    values["publication.name"] = GAZETTE
    edition = (
        str(issue["number"])
        if str(issue.get("number") or "").lower().startswith("special")
        else "Special"
        if issue.get("special")
        else str(issue.get("number") or "")
    )
    edition += " Bis" if issue.get("bis") else (" Ter" if issue.get("ter") else "")
    if edition.strip():
        values["publication.number"] = edition.strip()
    values["publication.publisher"] = gazette_publisher()
    values["text.form"] = "gazette_publication"
    values["expressions"] = [
        {"language": language, "script": "Latn", "direction": "ltr"}
        for language in LANGUAGES
        if language in entry["versions"]
    ]
    # Adopted in Kinyarwanda (or English): that version authoritative, the others official translations,
    # each with the paragraph that says so and its page.
    adopted = ADOPTED_IN.search(text)
    authority = "rw" if adopted and adopted.group(1).lower() in ("ikinyarwanda", "kinyarwanda") else None
    if adopted and adopted.group(1).lower() == "english":
        authority = "en"
    stating = stated(paragraphs, ADOPTED_IN) if authority else None
    if stating:
        legal["expressions"] = {
            "authority": {
                row["language"]: {
                    "value": "authoritative" if row["language"] == authority else "official_translation",
                    **stating,
                }
                for row in values["expressions"]
            }
        }
    elif translated:
        # "Translated into Kinyarwanda from French and English": those are the texts adopted.
        originals = {m.lower()[:2] for m in translated.groups() if m}
        originals = {"fr" if o == "fr" else "en" for o in originals}
        legal["expressions"] = {
            "authority": {
                row["language"]: {
                    "value": "authoritative" if row["language"] in originals else "official_translation",
                    "page": cover_page,
                    "evidence": translated.group(0),
                }
                for row in values["expressions"]
            }
        }
    purpose = next(
        (n for n in paragraphs if n.get("after_article") == "1" and n.get("purpose")),
        None,
    )
    if purpose:
        values["text.summary.text"] = purpose["text"]
        said("text.summary.text", purpose["text"][:300], purpose.get("page"), purpose["text"])
    for key in ("publication.name", "publication.kind", "publication.publisher", "text.form", "expressions"):
        if key in values and key not in evidence:
            said(key, values[key], None, f"the Official Gazette issue: {issue.get('name') or ''}".strip())
    return values, legal, inferred, evidence


def versions_nodes(lines: list[dict], language: str = "en") -> list[dict]:
    """A version's paragraphs (the English one's, unless named), each with the article it follows."""
    nodes = structure(lines, language) if lines else []
    current, purpose = None, False
    for node in nodes:
        if node.get("article") and node["kind"] == "heading":
            current = node["article"]
            purpose = bool(re.search(r"purpose|object|scope|aim", node["text"], re.I))
        elif node["kind"] == "paragraph":
            node["after_article"], node["purpose"] = current, purpose
    return nodes


# --- scanned pages: the layout of the OCR layer, the words of Document AI --------------------------------


def _fold(token: str) -> str:
    """A word for matching: no accents, case or punctuation ("Désireux," and "Desireux" match)."""
    import unicodedata

    plain = unicodedata.normalize("NFKD", token).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", plain)


def docai_columns(reading: dict, languages: int) -> list[str]:
    """Document AI's text of a page, as one text per language column: a page it read as a table of
    three columns gives each column's cells in order; otherwise its nodes in reading order."""
    nodes = [n for n in reading.get("nodes") or [] if n.get("kind") != "furniture"]
    tables = [n for n in nodes if n.get("kind") == "table"]
    if languages == 3 and tables:
        widest = max(tables, key=lambda t: sum(len(r) for r in t["header_rows"] + t["body_rows"]))
        rows = widest["header_rows"] + widest["body_rows"]
        if rows and max(len(r) for r in rows) == 3:
            return [" ".join(r[k]["text"] for r in rows if len(r) > k) for k in range(3)]
    parts = []
    for node in nodes:
        if node.get("kind") == "table":
            parts += [cell["text"] for row in node["header_rows"] + node["body_rows"] for cell in row]
        else:
            parts.append(" ".join(filter(None, [node.get("marker"), node.get("text")])))
    return [" ".join(parts)]


# A paragraph's number or letter ("a)", "3.", "(1)", "l.", "1º"): Document AI's layout reading leaves
# such numbering out of its text, so where only the OCR layer has it, it is kept.
MARKER_LIKE = re.compile(r"^[(\[]?(?:\d{1,3}|[a-zA-Z]{1,3}|[ivxlc]{1,5})[.)\]º°]?\)?$")


def correct_lines(lines: list[dict], better: str) -> list[dict]:
    """The lines of a column with their words checked against a second reading of the same text
    (the Layout Parser's): the two word sequences are aligned, and each line keeps a note of every
    difference (the word kept, the other reading's, and which reading that was).

    Which word is kept: on lines our OCR read, its words stand where it was sure of them, so the
    page reads as printed (the Gazette's own slips, its numbering); where it was unsure (broken or
    faint type), the second reading's words are taken. On lines of someone else's OCR layer, the
    second reading's words are taken, the apostrophes and numbering as printed kept.

    A table's words take part in the alignment, but its cells are left as they are: the second reading
    holds them too, and without them to match they were added to the nearest line of text, so the table
    was printed twice (a convention's contents, its page numbers in a table and again in the text). Words
    only the second reading has are never dropped for standing beside a table: before or after it they go
    to the nearest line of text; inside it, or on a page with no line of text, they are noted on the table
    for the reviewer to add, as is a cell the second reading reads otherwise."""
    import difflib

    owner, borrowed = [], []
    for k, line in enumerate(lines):
        if line.get("table"):
            cells = [
                cell["text"]
                for row in line["table"]["header_rows"] + line["table"]["body_rows"]
                for cell in row
            ]
        else:
            cells = [line["text"]]
        for word in " ".join(cells).split():
            owner.append(k)
            borrowed.append(word)
    good = better.split()
    matcher = difflib.SequenceMatcher(
        None, [_fold(w) for w in borrowed], [_fold(w) for w in good], autojunk=False
    )
    words: dict[int, list[str]] = {k: [] for k in range(len(lines))}
    notes: dict[int, list[tuple[str, str, str]]] = {k: [] for k in range(len(lines))}

    def letters(text: str) -> str:  # what a reader would call a different word: letters and accents
        return re.sub(r"[^\w]", "", text.lower())

    def same_glyphs(a: str, b: str) -> bool:  # only the apostrophe or quotation marks differ
        return re.sub(r"[’‘`´']", "'", a) == re.sub(r"[’‘`´']", "'", b)

    def sure(i: int) -> bool:  # a word our OCR read and was sure of, or a table's, whose cells stay as read
        line = lines[owner[i]]
        if line.get("table"):
            return True
        return "doubtful" in line and borrowed[i] not in line["doubtful"]

    def base(i: int) -> str:  # the name of the reading the lines come from
        return "OCR" if "doubtful" in lines[owner[i]] else "OCR layer"

    text_lines = [k for k, line in enumerate(lines) if not line.get("table")]

    def home_of(i1: int, i2: int) -> int:  # the line that takes the words only the second reading has there
        own = next((owner[i] for i in range(i1, i2) if not lines[owner[i]].get("table")), None)
        if own is not None:
            return own
        after = owner[i2] if i2 < len(owner) else None
        before = owner[i1 - 1] if i1 else None
        inside = i1 < i2 or (after is not None and after == before)
        if after is None and before is None:
            return 0
        if inside and lines[owner[i1]].get("table"):
            return owner[i1]
        for k in (after, before):
            if k is not None and not lines[k].get("table"):
                return k
        at = before if after is None else after
        return min(text_lines, key=lambda k: abs(k - at), default=at)

    opcodes = matcher.get_opcodes()
    # Words the OCR has and the second reading puts elsewhere (columns taken in another order):
    # where the OCR's sure words are kept, the second reading's copy of them is not added again. They are
    # kept only where every word of the run was sure (below): a sure word beside an unsure one goes with it,
    # and the second reading's copy must then stay, or both are lost (half of an Arabic page, 2026-12-26).
    kept_elsewhere = {
        _fold(borrowed[i])
        for op, i1, i2, _, _ in opcodes
        if op == "delete" and all(sure(i) for i in range(i1, i2))
        for i in range(i1, i2)
    }
    for op, i1, i2, j1, j2 in opcodes:
        if op == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2), strict=True):
                if same_glyphs(good[j], borrowed[i]):
                    words[owner[i]].append(borrowed[i])  # the apostrophe as printed
                elif sure(i):
                    words[owner[i]].append(borrowed[i])
                    if letters(good[j]) != letters(borrowed[i]):
                        notes[owner[i]].append((borrowed[i], good[j], "Layout Parser"))
                else:
                    words[owner[i]].append(good[j])
                    if letters(good[j]) != letters(borrowed[i]):
                        notes[owner[i]].append((good[j], borrowed[i], base(i)))
        elif op == "replace" and i2 - i1 == j2 - j1:
            # As many words on each side: each pair decided on its own.
            for i, j in zip(range(i1, i2), range(j1, j2), strict=True):
                if sure(i):
                    words[owner[i]].append(borrowed[i])
                    if letters(good[j]) != letters(borrowed[i]):
                        notes[owner[i]].append((borrowed[i], good[j], "Layout Parser"))
                else:
                    words[owner[i]].append(good[j])
                    if letters(good[j]) != letters(borrowed[i]):
                        notes[owner[i]].append((good[j], borrowed[i], base(i)))
        elif op == "replace" and all(sure(i) for i in range(i1, i2)):
            for i in range(i1, i2):
                words[owner[i]].append(borrowed[i])
            new, old = " ".join(good[j1:j2]), " ".join(borrowed[i1:i2])
            if letters(new) != letters(old):
                notes[owner[i1]].append((old, new, "Layout Parser"))
        elif op in ("replace", "insert"):
            home = home_of(i1, i2)
            added = good[j1:j2]
            if (
                op == "insert"
                and added
                and sum(_fold(w) in kept_elsewhere for w in added) >= 0.5 * len(added)
            ):
                # The same words, which the OCR read in another place and keeps there; any it lacks is noted.
                left = " ".join(w for w in added if _fold(w) not in kept_elsewhere)
                if letters(left):
                    notes[home].append(("", left, "Layout Parser"))
                continue
            if op == "replace":
                # Numbering only the OCR has (the Layout Parser leaves it out) stays with its line.
                for i in range(i1, i2):
                    if MARKER_LIKE.match(borrowed[i]) and _fold(borrowed[i]) not in {_fold(w) for w in added}:
                        words[owner[i]].append(borrowed[i])
            new, old = " ".join(added), " ".join(borrowed[i1:i2])
            if lines[home].get("table"):  # its cells stay as read: the other reading's words are noted
                if letters(new) != letters(old):
                    notes[home].append((old, new, "Layout Parser"))
                continue
            words[home].extend(added)
            if letters(new) != letters(old):
                notes[home].append((new, old, base(i1) if i1 < len(owner) else "OCR"))
        else:  # words only the OCR has: kept where it was sure; else numbering kept, symbols not
            if all(sure(i) for i in range(i1, i2)):
                for i in range(i1, i2):
                    words[owner[i]].append(borrowed[i])
                # Numbering the Layout Parser leaves out is no difference; other words are.
                old = " ".join(w for w in borrowed[i1:i2] if not MARKER_LIKE.match(w))
                if letters(old):
                    notes[owner[i1]].append((old, "", "Layout Parser"))
                continue
            kept = [w for w in borrowed[i1:i2] if MARKER_LIKE.match(w)]
            words[owner[i1]].extend(kept)
            dropped = " ".join(w for w in borrowed[i1:i2] if w not in kept)
            if letters(dropped):
                notes[owner[i1]].append(("", dropped, base(i1)))
    out = []
    for k, line in enumerate(lines):
        if line.get("table"):
            out.append({**line, "differences": notes[k]} if notes[k] else line)
            continue
        out.append({**line, "text": " ".join(words[k]), "read_by": "docai", "differences": notes[k]})
    return out


def _correct_by_column(columns: list[dict], reading: dict, keep: float = 0.8) -> tuple[list[dict], bool]:
    """Columns of different languages side by side (French and Kinyarwanda before about 2008), each
    with Document AI's words of its own column, and whether every column took them. Its reading of such
    a page goes from one language to the other (a heading in French, the same in Kinyarwanda, a French
    paragraph…) or leaves one out altogether, so its text taken as one, column after column, moved words
    from one column to the other or lost them (2026-12-11: 227 of 873 such pages lost a fifth of a
    column). Each of its paragraphs, and each cell of a page it read as a table (most pages of the
    oldest issues; a cell is not always in the column its place in the row says), is shared out by the
    words our OCR read in each column (_place). A column that would still lose more than a fifth of its
    words keeps the words our OCR read, and the page is not counted as read twice (correct_page), so it
    keeps its one_reading flag."""
    held = [{_fold(w) for line in c["lines"] for w in line["text"].split()} - {""} for c in columns]
    parts: list[list[str]] = [[] for _ in columns]
    last = 0
    for node in reading.get("nodes") or []:
        if node.get("kind") == "furniture":
            continue
        if node.get("kind") == "table":
            # A cell's place in a full row decides only where its words do not (an "ART. 26." both
            # columns' OCR missed).
            texts = [
                (cell["text"], k if len(row) == len(columns) else None)
                for row in node["header_rows"] + node["body_rows"]
                for k, cell in enumerate(row)
            ]
        else:
            texts = [(" ".join(filter(None, [node.get("marker"), node.get("text")])), None)]
        for text, place in texts:
            if text.strip():
                last = _place(text.split(), columns, held, parts, last if place is None else place)
    out, every = [], True
    for column, part in zip(columns, parts, strict=True):
        fixed = correct_lines(column["lines"], " ".join(part))
        before = sum(len(line["text"].split()) for line in column["lines"])
        after = sum(len(line["text"].split()) for line in fixed)
        if after >= keep * before:
            out.append({**column, "lines": fixed})
        else:
            out.append(column)
            every = False
    return out, every


def _place(
    words: list[str], columns: list[dict], held: list[set[str]], parts: list[list[str]], last: int = 0
) -> int:
    """One paragraph's words shared out among the columns by the words our OCR read in each; the column
    it ends in. It starts in the column that alone holds one of its first three words (Document AI reads
    "Article 18. Ingingo ya 18. Les dispositions…" as one paragraph: it starts in French, not where
    "Ingingo ya" is held), else the column holding most of its words; a heading of a number alone, the
    column of the language it reads as, else `last` (the column the paragraph before ended in:
    "Ingingo ya 93." after a Kinyarwanda paragraph whose heading our OCR missed). It goes over
    to another column where a word this one does not hold and the word after it are both held by that
    column, the next not by this one unless the first is a word of three letters or more (a list of names
    printed in both columns, a paragraph read on from one language into the other, "… n'iri tegeko.
    Article 19. Ingingo ya 19. …", where both columns hold "19"). A word held by
    one other column alone (a date our OCR misread here and read right there) or by none (read
    differently) stays where the paragraph is (2026-12-11 review: moved by one word, every word after it
    followed into the wrong column)."""
    folded = [_fold(w) for w in words]
    keyed = [k for k in folded if k]
    only = [[i for i in range(len(columns)) if k in held[i]] for k in keyed]
    here = next((holders[0] for holders in only[:3] if len(holders) == 1), None)
    if here is None:
        scores = [sum(1 for k in keyed if k in have) for have in held]
        here = max(range(len(columns)), key=lambda i: scores[i])
        if sum(1 for s in scores if s == scores[here]) > 1:  # no column holds more of it
            language = gazette_layout.language([" ".join(words)])[0]
            here = next((i for i, c in enumerate(columns) if c["language"] == language), last)
    position = 0
    for word, key in zip(words, folded, strict=True):
        if key:
            later = keyed[position + 1] if position + 1 < len(keyed) else None
            position += 1
            # A word this column lacks moves the paragraph where the next word is held there too: alone
            # there, or (for a word of three letters or more, not a number) in both ("Article 19." after a
            # Kinyarwanda paragraph). "N°" and the "32/01" both columns hold do not move it (2026-12-12
            # review: "ITEKA RYA PEREZIDA N° 32/01 RYO…" lost its number to the French column).
            word_like = len(key) >= 3 and not key.isdigit()
            if key not in held[here] and later and (later not in held[here] or word_like):
                here = next(
                    (i for i in range(len(columns)) if key in held[i] and later in held[i]),
                    here,
                )
        parts[here].append(word)
    return here


def correct_page(page: dict, reading: dict) -> dict:
    """A scanned page, split as its OCR layer lays it out, with Document AI's words. A page with no
    OCR lines has nothing to place the words in: it is left as it is (read it with OCR first)."""
    columns = [c for c in page["columns"]]
    if not any(c["lines"] for c in columns):
        return page
    if page["layout"] != "parallel" and side_by_side(page):
        corrected, every = _correct_by_column(columns, reading)
        # A page a column of which kept our OCR's words is not counted as read twice (rwanda.py).
        return {**page, "columns": corrected, "read_by": "docai" if every else "docai_part"}
    texts = docai_columns(reading, len(columns) if page["layout"] == "parallel" else 1)
    if len(texts) == len(columns):
        corrected = [
            {**c, "lines": correct_lines(c["lines"], t)} for c, t in zip(columns, texts, strict=True)
        ]
    else:
        # One text for the page: align it with the columns' lines taken in reading order.
        every = [line for c in columns for line in c["lines"]]
        fixed = correct_lines(every, texts[0])
        corrected, start = [], 0
        for c in columns:
            corrected.append({**c, "lines": fixed[start : start + len(c["lines"])]})
            start += len(c["lines"])
    return {**page, "columns": corrected, "read_by": "docai"}
