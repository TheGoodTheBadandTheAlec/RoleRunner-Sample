"""Shared HTTP headers for RoleRunner desktop API calls."""

from __future__ import annotations


ROLERUNNER_USER_AGENT = "RoleRunner Desktop/1.0"


def rolerunner_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {"User-Agent": ROLERUNNER_USER_AGENT}
    if extra:
        headers.update(extra)
    return headers
