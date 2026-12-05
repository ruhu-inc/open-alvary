"""South Africa's official languages as listings name them (ISO 639 codes), and the language pair a
gov.za Act title gives: Acts are gazetted in English and one other official language, and gov.za puts
the pair at the end of the title, "(English/ IsiXhosa)" or "(English / Sepedi)"."""

import re

# Each official written language: its code, the spelling used here, and the other names listings use.
LANGUAGES: dict[str, tuple[str, tuple[str, ...]]] = {
    "af": ("Afrikaans", ("afrikaans", "afr")),
    "en": ("English", ("english", "eng")),
    "nr": ("isiNdebele", ("isindebele", "ndebele", "south ndebele")),
    "xh": ("isiXhosa", ("isixhosa", "xhosa", "xho")),
    "zu": ("isiZulu", ("isizulu", "zulu")),
    "nso": ("Sepedi", ("sepedi", "northern sotho", "sesotho sa leboa", "pedi")),
    "st": ("Sesotho", ("sesotho", "southern sotho", "sotho")),
    "tn": ("Setswana", ("setswana", "tswana")),
    "ss": ("siSwati", ("siswati", "swati", "swazi")),
    "ve": ("Tshivenda", ("tshivenda", "venda", "tshivenḓa")),
    "ts": ("Xitsonga", ("xitsonga", "tsonga")),
}
BY_NAME = {alias: code for code, (_, aliases) in LANGUAGES.items() for alias in aliases}


def code_of(name: str) -> str | None:
    """The ISO 639 code of a language as a listing names it ('IsiXhosa', 'Sesotho sa Leboa', 'Eng')."""
    return BY_NAME.get(" ".join((name or "").lower().replace(".", " ").split()))


def name_of(code: str) -> str:
    return LANGUAGES[code][0]


PAIR = re.compile(r"\(([^()]*)\)\s*(?:\[[^\]]*\]\s*)*$")
SEPARATOR = re.compile(r"\s*(?:/|&|;|,|\band\b|\ben\b)\s*", re.I)


def language_pair(title: str) -> dict:
    """The languages a title's closing parentheses name: {'languages': ['en', 'xh'], 'language_names':
    [...], 'language_pair_as_listed': 'English/ IsiXhosa'}, or {} when the parentheses name no language.
    A part that is not a language is kept as listed ('languages_unrecognised'), never guessed."""
    match = PAIR.search(title or "")
    if not match:
        return {}
    parts = [p for p in SEPARATOR.split(match.group(1)) if p.strip()]
    codes, unknown = [], []
    for part in parts:
        code = code_of(part)
        if code and code not in codes:
            codes.append(code)
        elif not code:
            unknown.append(part.strip())
    if not codes:
        return {}
    out = {
        "languages": codes,
        "language_names": [name_of(c) for c in codes],
        "language_pair_as_listed": " ".join(match.group(1).split()),
    }
    if unknown:
        out["languages_unrecognised"] = unknown
    return out


def without_pair(title: str) -> str:
    """The title without its closing language pair and '[repealed]' marks."""
    match = PAIR.search(title or "")
    if match and language_pair(title):
        title = title[: match.start()]
    return " ".join(re.sub(r"\[[^\]]*\]\s*$", "", title or "").split())
