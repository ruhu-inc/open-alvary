"""AT05–11 fictional research reader. Run with python -m demo.quality.reader."""

import os
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict

from .continuity import digest
from .corrections import RAW, preview


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: Literal["en", "fr"] = "en"
    day: date = date(2025, 8, 1)
    document: Literal["dated", "pilot", "translation", "annex"] = "dated"
    section: int = 3
    pin: str | None = None


@dataclass
class Access:
    permitted: bool = True
    amendment: bool = True
    index: bool = True
    revision: int = 1
    stored_start: int = 101


EARLIER = date(2025, 1, 1)
AMEND = date(2025, 7, 1)
TRANSLATED = date(2025, 9, 1)
LATER = date(2025, 10, 1)
CUTOFF = date(2025, 11, 2)
GAP = "Coverage of amendments is incomplete. This quotation does not establish the wording in force on the requested date."
SUMMER = "No consolidated wording has been verified for 1 August 2025. This quotation is from the original enactment."
AUTUMN = "No consolidation in this language has been verified for 1 November 2025."
ORIGINAL = {"en": "3. A permit lasts one year.", "fr": "3. Un permis est valable un an."}
OCTOBER = "8. A permit lasts two years."
TRANSLATION = "Remplacer « un an » par « deux ans »."
PILOT_FR = "3. La présente loi entre en vigueur le 1er juillet."


def resolve(q, rights):
    if not rights.permitted:
        raise HTTPException(404, "Record only. No permitted text.")
    lang, day = q.language, q.day
    warnings = []
    n = q.section
    if q.document == "pilot":
        if n not in (2, 3) or (n == 2 and lang == "fr"):
            raise HTTPException(404, "No exact outer section")
        edition = "Amending Act"
        if lang == "en":
            snapshot = preview(RAW, 101)
            if snapshot["link"]["start"] != rights.stored_start:
                raise HTTPException(409, "Check the full text. This reference is under review.")
            raw = RAW
            start, end = snapshot["ranges"][n - 2]
        else:
            raw = PILOT_FR.encode()
            start, end = 0, len(raw)
        if day not in (date(2099, 6, 30), date(2099, 7, 1)):
            raise HTTPException(422, "Day outside pilot")
        cutoff = "2099-07-02"
        if n == 3:
            warnings.append(
                "Reviewed stop effective 1 July 2099."
                if day.day == 1
                else "Earlier reviewed position applies."
            )
    elif q.document == "annex":
        if lang != "en" or n != 1:
            raise HTTPException(404, "No matching annex")
        edition = "Annex"
        raw = b"1. Application form."
        start, end = 0, len(raw)
        cutoff = "2099-07-02"
        warnings.append("Source only. No dated review of the annex.")
    else:
        if day not in (date(2025, 6, 30), date(2025, 8, 1), date(2025, 11, 1)) or n != 3:
            raise HTTPException(422, "Outside the reviewed pilot dates or provision")
        cutoff = CUTOFF.isoformat()
        edition = "Original enactment · " + EARLIER.isoformat()
        words = ORIGINAL[lang]
        if q.document == "translation":
            if not rights.amendment or lang != "fr" or day < TRANSLATED:
                raise HTTPException(404, "No translation available")
            edition = "Translation of amendment A · " + TRANSLATED.isoformat()
            words = TRANSLATION
            warnings.append("Separate amending text. No consolidated section in this language.")
        elif not rights.amendment:
            warnings.append(GAP)
        elif day < AMEND:
            warnings.append("The change effective 1 July 2025 is future on this date.")
        elif day < LATER:
            warnings.append(SUMMER)
            warnings.append(
                "Amendment A took effect on 1 July 2025. This edition omits it."
                if lang == "en"
                else "The translation was unavailable on this date."
            )
        elif lang == "fr":
            warnings.append(AUTUMN)
        else:
            edition = "Consolidation · " + LATER.isoformat()
            words = OCTOBER
            n = 8
            warnings.append("Reviewed renumbering from section 3 to section 8 on 1 October 2025.")
        raw = words.encode()
        start, end = 0, len(raw)
    words = raw[start:end].decode()
    version = digest([q.document, lang, edition, sha256(raw).hexdigest()])
    pin = digest([version, n, start, end])
    if q.pin and q.pin != pin:
        raise HTTPException(409, "The requested passage could not be reopened.")
    url = "/?" + urlencode(q.model_dump(mode="json") | {"pin": pin})
    label = "Amendment to section 3" if q.document == "translation" else f"Section {n}"
    attribution = f"Fictional example · Open Alvary · {edition} · {lang} · {label}"
    copied = "\n".join([words, attribution, f"Requested {day} · Reviewed through {cutoff}", *warnings, url])
    return dict(
        text=words,
        language=lang,
        edition=edition,
        label=label,
        requested=str(day),
        cutoff=cutoff,
        warnings=warnings,
        version=version,
        pin=pin,
        start_byte=start,
        end_byte=end,
        link=url,
        copy=copied,
        comparison=digest([copied, rights.revision]),
    )


def application(access=None):
    rights = access or Access()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def private(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/")
    def page():
        return FileResponse(Path(__file__).with_name("reader.html"))

    @app.get("/exercise")
    def editor():
        return FileResponse(Path(__file__).with_name("exercise.html"))

    @app.get("/exercise/source")
    def source():
        return {"text": RAW.decode(), "revision": digest([RAW.hex(), "pilot-1"])}

    @app.get("/exercise/split")
    def split(offset: int, revision: str):
        from .continuity import Closed

        if revision != source()["revision"]:
            raise HTTPException(409, "Review the changed source")
        try:
            return preview(RAW, offset)
        except Closed:
            raise HTTPException(422, "This line cannot start an outer section") from None

    @app.post("/read")
    def read(q: Query):
        return resolve(q, rights)

    @app.post("/copy")
    def copy(q: Query, comparison: str):
        value = resolve(q, rights)
        if not q.pin or comparison != value["comparison"]:
            raise HTTPException(409, "Refresh the preview")
        return {"copy": value["copy"]}

    @app.post("/machine")
    def machine(q: Query):
        try:
            return {"result": resolve(q, rights)}
        except HTTPException as exc:
            return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    @app.get("/search")
    def search(country: str):
        if country != "pilot":
            raise HTTPException(404, "Outside the covered jurisdiction")
        if not rights.permitted:
            return {"status": "Record only"}
        if not rights.index:
            raise HTTPException(503, "The text index is unavailable")
        return {
            "status": "Quoted section 5 within section 2",
            "start": 69,
            "end": 97,
            "text": RAW[69:97].decode(),
        }

    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        application(), host="127.0.0.1", port=int(os.environ.get("UI_PORT", "49671")), access_log=False
    )
