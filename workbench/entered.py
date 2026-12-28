"""What a reviewer types, checked as it is saved: words, dates as far as they are known, and addresses."""

import re

PARTIAL_DATE = re.compile(r"\d{4}(-\d{2}(-\d{2})?)?")
URL = re.compile(r"https?://\S{3,1990}")


class Refused(Exception):
    """A rule of what is being written refuses this: the HTTP status and the words for the reviewer."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _text(value, limit: int, what: str, required: bool = False) -> str | None:
    value = " ".join(str(value or "").split())
    if not value:
        if required:
            raise Refused(422, f"{what} is needed")
        return None
    if len(value) > limit:
        raise Refused(422, f"{what} is longer than {limit} characters")
    return value


def _day(value, what: str) -> str | None:
    value = str(value or "").strip()
    if not value:
        return None
    if not PARTIAL_DATE.fullmatch(value):
        raise Refused(422, f"{what} is a year, a month (2019-04) or a day (2019-04-30)")
    return value


def _url(value, what: str) -> str | None:
    value = str(value or "").strip()
    if not value:
        return None
    if not URL.fullmatch(value):
        raise Refused(422, f"{what} is an http:// or https:// address")
    return value
