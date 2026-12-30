"""OpenAI's Responses API, as much of it as the assistant uses: one tool call, or one streamed answer.

``store`` is false, so OpenAI keeps no conversation; its abuse-monitoring logs still last up to 30 days."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

import httpx

WRITER, FINDER = "gpt-6.2-sol", "gpt-6-luna"
# US dollars per million tokens (input, cache write, cached, output), read 2026-12-28. Sol's cached price was
# not read, so it is counted in full.
PRICE = {WRITER: (2, 2.5, 2, 10), FINDER: (0.10, 0.125, 0.01, 0.50)}
RETRY = {429, 500, 502, 503}


def _again(status: int, attempt: int) -> bool:
    """Whether to send it once more. A 400 is tried twice: on 2026-12-28 about one request in a hundred was
    refused with one, and the same words were taken when sent again. A refused request is not charged."""
    return attempt < 2 if status in RETRY else status == 400 and attempt < 1


def _failed(r: httpx.Response) -> ModelError:
    # Even a provider error code may contain submitted text.
    return ModelError(f"status {r.status_code}")


class ModelError(RuntimeError):
    """The provider did not answer. Its own words are never shown: a refused key can be quoted back in them."""


@dataclass
class Spend:
    """What one question has cost so far; calls run side by side, so it is counted under a lock."""

    dollars: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, model: str, usage: dict) -> None:
        inside = usage.get("input_tokens_details") or {}
        read, kept = inside.get("cached_tokens") or 0, inside.get("cache_write_tokens") or 0
        fresh = usage.get("input_tokens", 0) - read - kept
        p = PRICE[model]
        cost = (fresh * p[0] + kept * p[1] + read * p[2] + usage.get("output_tokens", 0) * p[3]) / 1e6
        with self.lock:
            self.dollars += cost


class Model:
    def __init__(self, key: str, base: str = "https://api.openai.com/v1", client: httpx.Client | None = None):
        self._client = client or httpx.Client(timeout=httpx.Timeout(45, connect=10))
        self._base, self._head = base, {"Authorization": f"Bearer {key}"}

    def _body(self, model: str, system: str, messages: list[dict], effort: str, room: int) -> dict:
        return {
            "model": model,
            "instructions": system,
            "input": messages,
            "max_output_tokens": room,
            "reasoning": {"effort": effort},
            "store": False,
        }

    def call(self, spend: Spend, system: str, asked: str, tool: dict, *, effort: str) -> dict:
        """The arguments of the one tool the finder is given, or {} when it did not call it."""
        body = self._body(FINDER, system, [{"role": "user", "content": asked}], effort, 8000)
        body["tools"] = [{"type": "function", "strict": False, **tool}]
        body["tool_choice"] = {"type": "function", "name": tool["name"]}
        for attempt in range(3):
            try:
                r = self._client.post(self._base + "/responses", json=body, headers=self._head)
            except httpx.HTTPError as e:
                raise ModelError(type(e).__name__) from None  # not retried: the first try may be charged
            if _again(r.status_code, attempt):
                time.sleep(1 + 2 * attempt)
                continue
            break
        if r.status_code != 200:
            raise _failed(r)
        try:
            said = r.json()
        except ValueError:
            raise ModelError("invalid response") from None
        if not isinstance(said, dict):
            raise ModelError("invalid response")
        spend.add(FINDER, said.get("usage") or {})
        for item in said.get("output") or []:
            if item.get("type") == "function_call" and item.get("name") == tool["name"]:
                try:
                    args = json.loads(item["arguments"])
                except ValueError:
                    return {}
                return args if isinstance(args, dict) else {}
        return {}

    def write(
        self, spend: Spend, system: str, messages: list[dict], *, room: int
    ) -> Iterator[tuple[str, str]]:
        """The answer as it is written: ("text", words)..., then ("end", ok | cut_short | refused)."""
        body = self._body(WRITER, system, messages, "medium", room) | {"stream": True}
        try:
            for attempt in range(3):
                with self._client.stream(
                    "POST", self._base + "/responses", json=body, headers=self._head
                ) as r:
                    if _again(r.status_code, attempt):
                        time.sleep(1 + 2 * attempt)
                        continue
                    if r.status_code != 200:
                        r.read()
                        raise _failed(r)
                    refused, told, said = False, False, 0
                    try:
                        for line in r.iter_lines():
                            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                                continue
                            event = json.loads(line[5:])
                            kind = event.get("type")
                            if kind in ("response.output_text.delta", "response.refusal.delta"):
                                if not isinstance(event["delta"], str):
                                    raise ModelError("invalid text")
                                refused, said = refused or "refusal" in kind, said + len(event["delta"])
                                yield "text", event["delta"]
                            elif kind in ("response.completed", "response.incomplete"):
                                spend.add(WRITER, event["response"].get("usage") or {})
                                told = True
                                cut = kind == "response.incomplete"
                                yield "end", "refused" if refused else "cut_short" if cut else "ok"
                                return
                            elif kind in ("response.failed", "error"):
                                raise ModelError("failed while writing")
                        raise ModelError("the answer stopped early")
                    except (ValueError, TypeError, KeyError, AttributeError):
                        raise ModelError("invalid stream") from None
                    finally:
                        # An answer that is stopped, or breaks off, is charged for all the same, but the bill never
                        # comes: it is estimated, at four characters a token.
                        if not told:
                            sent = len(system) + sum(len(m["content"]) for m in messages)
                            spend.add(WRITER, {"input_tokens": sent // 4, "output_tokens": said // 4})
        except httpx.HTTPError as e:
            raise ModelError(type(e).__name__) from None
