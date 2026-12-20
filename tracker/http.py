"""Polite HTTP: one honest user agent, a pause between requests, no tricks.

If a site answers with a bot check (Cloudflare and similar), the tracker records the
source as blocked and moves on. It never tries to get around the check.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

USER_AGENT = (
    "dublin-cost-rental-tracker/1.0 "
    "(+https://github.com/bilal-akbar-9/dublin-cost-rental-tracker; personal alert bot)"
)

# Titles and texts of bot-check interstitial pages. (A page that merely loads a captcha
# script for a contact form, like Oaklee's, is not a challenge.)
CHALLENGE_MARKERS = (
    "<title>Just a moment...</title>",
    "Attention Required! | Cloudflare",
    "cf-browser-verification",
    "Please wait while your request is being verified",
    "<title>One moment, please...</title>",
)


class Blocked(Exception):
    """The site served a bot check instead of the page."""


class FetchError(Exception):
    pass


def looks_like_challenge(status: int, body: str) -> bool:
    head = body[:6000]
    if any(m in head for m in CHALLENGE_MARKERS):
        return True
    return status in (403, 429, 503) and "cloudflare" in head.lower()


class Fetcher:
    def __init__(self, delay: float = 1.0, timeout: float = 30.0):
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": USER_AGENT, "Accept-Language": "en-IE,en;q=0.8"}
        )
        self.delay = delay
        self.timeout = timeout
        self.count = 0
        self._last_host_hit: dict[str, float] = {}

    def _wait(self, url: str) -> None:
        host = urlparse(url).netloc
        last = self._last_host_hit.get(host)
        if last is not None:
            gap = time.monotonic() - last
            if gap < self.delay:
                time.sleep(self.delay - gap)
        self._last_host_hit[host] = time.monotonic()

    def get(self, url: str, *, json: bool = False):
        last_exc: Exception | None = None
        for attempt in range(2):  # one retry, for network hiccups only
            self._wait(url)
            self.count += 1
            try:
                r = self.session.get(url, timeout=self.timeout)
            except requests.RequestException as exc:
                last_exc = exc
                time.sleep(3)
                continue
            body = r.text
            if looks_like_challenge(r.status_code, body):
                raise Blocked(f"{urlparse(url).netloc} served a bot check (HTTP {r.status_code})")
            if r.status_code >= 500 and attempt == 0:
                time.sleep(3)
                continue
            if r.status_code != 200:
                raise FetchError(f"HTTP {r.status_code} for {url}")
            return r.json() if json else body
        raise FetchError(f"{url}: {last_exc}")


class FixtureFetcher:
    """Serves saved pages instead of the network. Used by the tests."""

    def __init__(self, mapping: dict[str, str], root: str | os.PathLike):
        self.mapping = mapping
        self.root = Path(root)
        self.count = 0
        self.requested: list[str] = []

    def get(self, url: str, *, json: bool = False):
        import json as _json

        self.count += 1
        self.requested.append(url)
        for prefix, name in self.mapping.items():
            if url == prefix or url.startswith(prefix + "#"):
                text = (self.root / name).read_text(encoding="utf-8")
                if looks_like_challenge(200, text):
                    raise Blocked(f"{urlparse(url).netloc} served a bot check")
                return _json.loads(text) if json else text
        raise FetchError(f"no fixture for {url}")
