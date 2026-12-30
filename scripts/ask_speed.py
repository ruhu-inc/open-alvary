"""Measure 20 signed-in Ask requests, one at a time. This uses the account's AI allowance.

Run python -m scripts.ask_speed --origin https://your-site with a dedicated test account.
Sign in there first. Supply only the oa_console session value at the private prompt.
No session, question, answer or response body is written to disk.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import statistics
import sys
import time
import warnings
from urllib.parse import urlsplit

import httpx

PATH = "/console/api/v1/ask"
QUESTIONS = (
    "How long does a public institution have to answer an information request?",
    "Can I deduct rent from my Nigerian income tax?",
    "Is it legal to tattoo a sixteen-year-old?",
    "How many children can one person foster?",
    "What happens to someone who has been on death row for more than ten years?",
    "Does the fuel charge apply to cooking gas?",
    "Can I be forced to give evidence at my own criminal trial?",
    "How long can a state of emergency last?",
    "Is offering to double money through a ritual a crime?",
    "Can I pay cash for shares on the Nigerian stock market?",
    "When can I appeal a decision of the Securities and Exchange Commission?",
    "How long do I have to appeal to the Supreme Court in a civil case?",
    "Can I file a pre-election case at the Federal High Court on a Sunday?",
    "A prison sentence ends on a public holiday. When is the prisoner released?",
    "Is there tax on the gain from selling my own house and private car?",
    "Does a shop charge VAT on baby products, school textbooks and wheelchairs?",
    "Can a single woman of 32 adopt a baby boy or foster him?",
    "May I take a mobile phone to a relative in prison?",
    "What is the minimum age to run for President?",
    "What is the VAT rate under the Nigeria Tax Act 2025?",
)


def origin(value: str) -> str:
    url = urlsplit(value)
    local = url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost", "::1")
    if (
        (url.scheme != "https" and not local)
        or not url.hostname
        or url.username is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise argparse.ArgumentTypeError("Give an HTTPS origin or a local test server.")
    return value.rstrip("/")


def measure(client: httpx.Client, organisation: str | None) -> int:
    state = client.get(PATH)
    state.raise_for_status()
    access = state.json()
    choices = [
        o["id"]
        for o in access["organisations"]
        if not o["paused"]
        and o["usage"]["state"] != "used_up"
        and (organisation is None or organisation == o["id"])
    ]
    if len(choices) != 1:
        print("Choose one active test organisation with --organisation and check its allowance.")
        return 1
    headers = {"X-CSRF-Token": access["csrf"], "Origin": str(client.base_url).rstrip("/")}
    first, end = [], []
    for number, question in enumerate(QUESTIONS, 1):
        body = {"question": question, "organisation": choices[0], "jurisdiction": "ng", "history": []}
        word, finished = None, False
        start = time.monotonic()
        try:
            with client.stream("POST", PATH, json=body, headers=headers) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line:
                        continue
                    event = json.loads(line)
                    if event["type"] == "text" and word is None and re.search(r"\w", event["text"]):
                        word = time.monotonic() - start
                    if event["type"] == "done":
                        finished = event["status"] == "ok"
                    if event["type"] == "error":
                        break
            elapsed = time.monotonic() - start
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            finished = False
        if not finished or word is None:
            print(f"Request {number} failed. Stopped after {len(first)} complete answers.")
            return 1
        first.append(word)
        end.append(elapsed)
        print(f"{number:02d}  first word {word:.3f}s  end {elapsed:.3f}s", flush=True)
    for label, times in (("First word", first), ("End", end)):
        print(f"{label}  median {statistics.median(times):.3f}s  slowest {max(times):.3f}s")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", type=origin, default="http://127.0.0.1:8130")
    parser.add_argument("--organisation")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("Use a private terminal for the test session.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        session = getpass.getpass("Test account oa_console session (hidden): ").strip()
    if not session:
        parser.error("A test session is required.")
    try:
        with httpx.Client(
            base_url=args.origin,
            cookies={"oa_console": session},
            timeout=150,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            return measure(client, args.organisation)
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        print("Cannot start. Check the test session and Ask availability.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
