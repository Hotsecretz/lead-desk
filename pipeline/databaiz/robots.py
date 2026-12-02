"""Respect each website's robots.txt AND its AI content signals.

Two separate questions, checked before anything is fetched:
  1. May an automated tool fetch this page at all?  (Allow / Disallow)
  2. May the content be fed into an AI model?       (Content-Signal: ai-input)

Kenya Law, for example, publishes `Content-Signal: ai-input=no` and
disallows its judgment and gazette paths for all automated agents. The
pipeline will NOT process such a source unless sources.yaml records that
the newsroom has written permission (`permission: "..."`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlparse

USER_AGENT_TOKEN = "leaddesk"
# The tool was called DatabAIz until Dec 2026. A site may still name that
# token, so rules for BOTH names are obeyed: the stricter one wins. A rename
# must never be a way round a block.
USER_AGENT_TOKENS = ("leaddesk", "databaiz")


@dataclass
class Rules:
    allows: list[str] = field(default_factory=list)
    disallows: list[str] = field(default_factory=list)
    signals: dict[str, str] = field(default_factory=dict)
    crawl_delay: float | None = None
    found: bool = True
    unreachable: bool = False     # robots.txt could not be read (server error / network / 429)

    def can_fetch(self, url: str) -> bool:
        if self.unreachable:
            return False          # like Google: if we cannot read the rules, we wait
        p = urlparse(url)
        target = _decode(p.path or "/") + (("?" + _decode(p.query)) if p.query else "")
        best_len, allowed = -1, True
        for rule, verdict in [(r, True) for r in self.allows] + [(r, False) for r in self.disallows]:
            if not rule or not _match(_decode(rule), target):
                continue
            if len(rule) > best_len or (len(rule) == best_len and verdict):
                best_len, allowed = len(rule), verdict      # longest rule wins; Allow wins ties
        return allowed

    @property
    def ai_input_allowed(self) -> bool:
        return self.signals.get("ai-input", "yes") != "no"


def _decode(s: str) -> str:
    return unquote(s)


def _match(rule: str, target: str) -> bool:
    pattern = re.escape(rule).replace(r"\*", ".*")
    if pattern.endswith(r"\$"):
        pattern = pattern[:-2] + "$"
    return re.match(pattern, target) is not None


def parse(text: str, agent: str = USER_AGENT_TOKEN) -> Rules:
    """Rules for `agent`, following RFC 9309: if groups name our agent, merge
    those; otherwise merge every `*` group. Content-Signal lines are collected
    from the chosen groups AND from lines outside any group, and a single
    'no' anywhere wins (when in doubt, do not feed the AI)."""
    groups: list[tuple[list[str], list[tuple[str, str]]]] = []
    global_lines: list[tuple[str, str]] = []
    agents: list[str] = []
    lines: list[tuple[str, str]] = []
    last_was_agent = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if not last_was_agent and agents:
                groups.append((agents, lines))
                agents, lines = [], []
            agents.append(value.lower())
            last_was_agent = True
        else:
            if agents:
                lines.append((key, value))
            else:
                global_lines.append((key, value))
            last_was_agent = False
    if agents:
        groups.append((agents, lines))

    token = agent.lower().split("/")[0].strip()
    mine = [body for names, body in groups if token in names]
    chosen = mine or [body for names, body in groups if "*" in names]
    rules = Rules()
    signal_lines = [kv for kv in global_lines if kv[0] == "content-signal"]
    for body in chosen:
        for key, value in body:
            if key == "allow":
                rules.allows.append(value)
            elif key == "disallow":
                rules.disallows.append(value)
            elif key == "crawl-delay":
                try:
                    rules.crawl_delay = max(rules.crawl_delay or 0, float(value))
                except ValueError:
                    pass
            elif key == "content-signal":
                signal_lines.append((key, value))
    for _, value in signal_lines:
        for part in value.split(","):
            if "=" in part:
                k, v = (x.strip().lower() for x in part.split("=", 1))
                if rules.signals.get(k) != "no":        # a 'no' is never overridden
                    rules.signals[k] = v
    return rules


@dataclass
class AllRules:
    """The rules for every token we answer to; each must allow."""
    parts: list

    @property
    def found(self):
        return self.parts[0].found

    @property
    def unreachable(self):
        return any(r.unreachable for r in self.parts)

    @property
    def crawl_delay(self):
        delays = [r.crawl_delay for r in self.parts if r.crawl_delay]
        return max(delays) if delays else None

    def can_fetch(self, url: str) -> bool:
        return all(r.can_fetch(url) for r in self.parts)

    @property
    def ai_input_allowed(self) -> bool:
        return all(r.ai_input_allowed for r in self.parts)


def parse_all(text: str) -> AllRules:
    return AllRules([parse(text, t) for t in USER_AGENT_TOKENS])


class RobotsCache:
    def __init__(self, web):
        self.web = web
        self.cache: dict[str, Rules] = {}

    def rules_for(self, url: str) -> Rules:
        p = urlparse(url)
        host = f"{p.scheme}://{p.netloc}"
        if host not in self.cache:
            try:
                r = self.web.get(host + "/robots.txt", max_bytes=512 * 1024)
                if r.status == 200:
                    self.cache[host] = parse_all(r.text)
                elif 400 <= r.status < 500 and r.status != 429:
                    self.cache[host] = Rules(found=False)   # no robots.txt = no restrictions
                else:
                    self.cache[host] = Rules(found=False, unreachable=True)
            except Exception:
                self.cache[host] = Rules(found=False, unreachable=True)
        return self.cache[host]
