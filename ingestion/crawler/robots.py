"""robots.txt fetching + rule evaluation.

The crawler must respect robots.txt before fetching anything from a host.
This module fetches `/robots.txt` once per host, parses the group(s) that
apply to our user agent, and answers allow/disallow per path. Fetch is
injected so tests run fully offline; a failure to fetch robots.txt is
treated as *disallow-all* for that host in `strict` mode (safe default).
"""

from __future__ import annotations

import fnmatch
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


@dataclass
class RobotsRules:
    """Allow/Disallow patterns for the matching user-agent group."""

    allow: list[str] = field(default_factory=list)
    disallow: list[str] = field(default_factory=list)
    crawl_delay: float | None = None

    def is_allowed(self, path: str) -> bool:
        # Longest matching pattern wins (per RFC 9309); allow wins ties.
        path = path or "/"
        best_len = -1
        verdict: bool | None = None
        for pattern in self.allow:
            if _matches(pattern, path) and len(pattern) >= best_len:
                best_len, verdict = len(pattern), True
        for pattern in self.disallow:
            if _matches(pattern, path) and len(pattern) > best_len:
                best_len, verdict = len(pattern), False
        return True if verdict is None else verdict


def _matches(pattern: str, path: str) -> bool:
    if pattern == "/":
        return True
    # robots.txt patterns: '*' wildcard, trailing '$' anchors to end.
    anchored = pattern.endswith("$")
    pat = pattern[:-1] if anchored else pattern
    if anchored:
        return fnmatch.fnmatchcase(path, pat) if "*" in pat else path == pat
    return fnmatch.fnmatchcase(path, pat + "*") if "*" in pat else path.startswith(pat)


def parse_robots(text: str, user_agent: str) -> RobotsRules:
    """Extract the rules for `user_agent` (falling back to `*`)."""
    groups: list[tuple[list[str], list[tuple[str, str]], float | None]] = []
    agents: list[str] = []
    rules: list[tuple[str, str]] = []
    delay: float | None = None

    def flush() -> None:
        if agents:
            groups.append((list(agents), list(rules), delay))

    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key_l, value_l = key.lower(), value
        if key_l == "user-agent":
            if rules:
                flush()
                agents, rules, delay = [], [], None
            agents.append(value_l.lower())
        elif key_l in ("allow", "disallow") and agents:
            rules.append((key_l, value_l))
        elif key_l == "crawl-delay" and agents:
            try:
                delay = float(value_l)
            except ValueError:
                pass
    flush()

    ua = user_agent.lower()
    chosen: tuple[list[tuple[str, str]], float | None] | None = None
    wildcard: tuple[list[tuple[str, str]], float | None] | None = None
    for group_agents, group_rules, group_delay in groups:
        if ua in group_agents or any(a in ua for a in group_agents if a != "*"):
            chosen = (group_rules, group_delay)
            break
        if "*" in group_agents and wildcard is None:
            wildcard = (group_rules, group_delay)
    selected = chosen or wildcard
    if selected is None:
        return RobotsRules()
    group_rules, group_delay = selected
    return RobotsRules(
        allow=[v for k, v in group_rules if k == "allow" and v],
        disallow=[v for k, v in group_rules if k == "disallow" and v],
        crawl_delay=group_delay,
    )


class RobotsCache:
    """Per-host robots.txt cache with an injectable fetcher."""

    def __init__(
        self,
        fetch_text: Callable[[str], str | None],
        *,
        user_agent: str,
        strict: bool = True,
    ) -> None:
        self._fetch_text = fetch_text
        self._user_agent = user_agent
        self._strict = strict
        self._cache: dict[str, RobotsRules | None] = {}
        self._sitemaps: dict[str, list[str]] = {}

    def rules_for(self, url: str) -> RobotsRules | None:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin in self._cache:
            return self._cache[origin]
        try:
            text = self._fetch_text(f"{origin}/robots.txt")
        except Exception as exc:  # noqa: BLE001 - network failure handling
            logger.warning("robots.txt fetch failed for %s: %s", origin, exc)
            text = None
        if text is None:
            # Unreachable robots.txt: strict mode disallows the whole host.
            rules: RobotsRules | None = RobotsRules(disallow=["/"]) if self._strict else RobotsRules()
        else:
            rules = parse_robots(text, self._user_agent)
        self._cache[origin] = rules
        return rules

    def is_allowed(self, url: str) -> bool:
        rules = self.rules_for(url)
        if rules is None:
            return False
        return rules.is_allowed(urlparse(url).path or "/")

    def crawl_delay_for(self, url: str) -> float | None:
        """Robots.txt Crawl-delay for this host's agent group, if any."""
        rules = self.rules_for(url)
        return rules.crawl_delay if rules is not None else None

    def sitemaps_for(self, url: str) -> list[str]:
        """`Sitemap:` URLs advertised in this host's robots.txt."""
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin in self._sitemaps:
            return list(self._sitemaps[origin])
        try:
            text = self._fetch_text(f"{origin}/robots.txt")
        except Exception:  # noqa: BLE001 - discovery is best-effort
            text = None
        urls: list[str] = []
        if text:
            for line in text.splitlines():
                key, _, value = line.partition(":")
                if key.strip().lower() == "sitemap" and value.strip():
                    urls.append(value.strip())
        self._sitemaps[origin] = urls
        return list(urls)
