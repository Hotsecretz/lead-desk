"""Reads the settings files and environment variables in one place."""
from __future__ import annotations

import datetime as dt
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent          # .../pipeline
CONFIG_DIR = ROOT / "config"
PROMPT_DIR = ROOT / "prompts"


@dataclass
class Source:
    id: str
    name: str
    short_name: str
    kind: str
    url: str
    enabled: bool = True
    max_items: int = 15
    triage: list[str] = field(default_factory=list)
    split: str | None = None
    link_pattern: str | None = None
    link_scope: str | None = None     # CSS selector: only look for links inside this
    permission: str | None = None     # written permission reference, if the site requires one

    def resolved_url(self, today: dt.date | None = None) -> str:
        today = today or dt.date.today()
        return self.url.replace("{year}", str(today.year))


def load_sources(path: Path | None = None) -> list[Source]:
    path = path or CONFIG_DIR / "sources.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: list[Source] = []
    seen: set[str] = set()
    for raw in data.get("sources", []):
        src = Source(**raw)
        if src.id in seen:
            raise ValueError(f"Duplicate source id in sources.yaml: {src.id}")
        seen.add(src.id)
        out.append(src)
    return out


def read_text(name: str) -> str:
    return (CONFIG_DIR / name).read_text(encoding="utf-8")


def load_checklist() -> dict:
    """The newsroom's fixed ladder boxes (config/checklist.yaml), checked
    strictly: see checklist.py."""
    from .checklist import parse_checklist
    return parse_checklist(read_text("checklist.yaml"), [s.id for s in load_sources()])


def rules_fingerprint() -> str:
    """Short hash of the editorial configuration, stored with every lead so
    you can tell which version of the rules produced it."""
    blob = "".join(read_text(n) for n in
                   ("house_rules.md", "severity_rubric.md", "red_flags.md", "checklist.yaml"))
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


from .providers import AI_KEY_VARS  # noqa: E402  (provider -> key name, from the registry)


def env(name: str, default: str = "") -> str:
    """A setting from the environment with surrounding spaces and newlines
    removed. A value pasted into GitHub with a stray newline then works the
    same in the daily run as in the setup check (which strips too)."""
    return (os.getenv(name) or default).strip()


@dataclass
class Settings:
    database_url: str | None
    provider: str
    model: str | None
    api_key: str | None
    contact_email: str
    max_text_chars: int
    max_pdf_bytes: int
    request_delay: float

    @classmethod
    def from_env(cls) -> "Settings":
        provider = env("LLM_PROVIDER").lower()      # "" = Settings or automatic (providers.plan)
        key_var = AI_KEY_VARS.get(provider)
        return cls(
            database_url=env("DATABASE_URL") or None,
            provider=provider,
            model=env("LLM_MODEL") or None,
            api_key=(env(key_var) or None) if key_var else None,
            contact_email=env("CONTACT_EMAIL") or "newsroom@example.com",
            max_text_chars=int(env("MAX_TEXT_CHARS") or "60000"),
            max_pdf_bytes=int(env("MAX_PDF_BYTES") or str(40 * 1024 * 1024)),
            request_delay=float(env("REQUEST_DELAY_SECONDS") or "2"),
        )
