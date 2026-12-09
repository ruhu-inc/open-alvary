"""The request limits that apply to a credential: its organisation's plan, narrowed by its project's caps
(projects plan, phase 6).

A project's caps are ceilings, never reservations: every project's may add up to more than the plan, and
the organisation's limits always apply as well. A cap above the plan (left from before the plan was
lowered) stays stored, and the plan's value is what applies.
"""

from __future__ import annotations

from dataclasses import dataclass

CAPS = ("requests_per_minute", "burst", "concurrency", "bytes_per_day")
# What the key check assumes where a plan's allowance leaves a value out (api/credentials.py).
DEFAULT_RATE, DEFAULT_CONCURRENCY = 60, 8
MAX_CAP = 10**13  # no plan comes near; keeps a typing slip from being stored


@dataclass(frozen=True)
class Plan:
    rate: int
    burst: int
    concurrency: int
    bytes_per_day: int  # 0: none enforced

    @classmethod
    def of(cls, allowance: dict | None) -> Plan:
        allowance = allowance or {}
        rate = max(1, int(allowance.get("requests_per_minute", DEFAULT_RATE)))
        return cls(
            rate=rate,
            burst=max(1, int(allowance.get("burst", rate))),
            concurrency=max(1, int(allowance.get("concurrency", DEFAULT_CONCURRENCY))),
            bytes_per_day=max(0, int(allowance.get("bytes_per_day") or 0)),
        )

    def ceiling(self, name: str) -> int | None:
        """The plan's value for a cap; None where the plan sets none (bytes)."""
        value = {
            "requests_per_minute": self.rate,
            "burst": self.burst,
            "concurrency": self.concurrency,
            "bytes_per_day": self.bytes_per_day,
        }[name]
        return value or None


@dataclass(frozen=True)
class Project:
    """The project's own limits as they apply now; None where it sets none (the organisation's applies)."""

    rate: int | None
    burst: int | None
    concurrency: int | None
    bytes_per_day: int | None

    @property
    def admits(self) -> bool:
        return self.rate is not None


def stored(caps: dict | None) -> dict[str, int]:
    """The caps a project holds, keeping only whole numbers of at least 1 under known names."""
    found = {}
    for name in CAPS:
        value = (caps or {}).get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            found[name] = value
    return found


def effective(plan: Plan, caps: dict | None) -> Project:
    """A project's caps narrowed by the plan. A rate cap without a burst gets the smaller of the plan's
    burst and the capped rate, so a low rate cannot be spent all at once."""
    caps = stored(caps)
    rate = min(caps["requests_per_minute"], plan.rate) if "requests_per_minute" in caps else None
    burst = caps.get("burst")
    if burst is not None:
        burst = min(burst, plan.burst)
        rate = rate if rate is not None else plan.rate  # a burst alone caps the bucket the plan refills
    elif rate is not None:
        burst = min(plan.burst, rate)
    concurrency = min(caps["concurrency"], plan.concurrency) if "concurrency" in caps else None
    daily = caps.get("bytes_per_day")
    if daily is not None and plan.bytes_per_day:
        daily = min(daily, plan.bytes_per_day)
    return Project(rate=rate, burst=burst, concurrency=concurrency, bytes_per_day=daily)


def check(caps: object, plan: Plan | None) -> dict[str, int]:
    """Validate caps sent to be stored: only known names, each a whole number from 1 to the plan's value
    (null or absent: none). Raises ValueError with a message for a person."""
    if not isinstance(caps, dict):
        raise ValueError("Send the limits as an object.")
    unknown = sorted(set(caps) - set(CAPS))
    if unknown:
        raise ValueError(f"Unknown limit: {', '.join(unknown)}.")
    found = {}
    for name in CAPS:
        value = caps.get(name)
        if value is None:
            continue
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_CAP:
            raise ValueError(f"{LABELS[name]} must be a whole number of at least 1.")
        ceiling = plan.ceiling(name) if plan else None
        if ceiling is not None and value > ceiling:
            raise ValueError(f"{LABELS[name]} can be at most the plan's {ceiling:,}.")
        found[name] = value
    return found


LABELS = {
    "requests_per_minute": "Requests a minute",
    "burst": "Burst",
    "concurrency": "Requests at once",
    "bytes_per_day": "Data a day",
}
