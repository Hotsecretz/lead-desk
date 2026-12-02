"""Step 4 - ANALYSE: ask an AI model to turn a segment into a structured lead.

The model is one replaceable part. The services and their defaults are in
providers.py; which one runs is chosen in the dashboard (Settings > AI) or
with LLM_PROVIDER / LLM_MODEL (see providers.plan). `Chain` moves to the next
service in the order when one refuses the key or runs out of quota.
The 'mock' provider needs no key and no internet: it is used by the tests
and for a dry run, so you can see the whole pipeline work for free.
"""
from __future__ import annotations

import json
import re

import requests

from .config import PROMPT_DIR, read_text

PROMPT_VERSION = "lead-v1.3"   # 1.1: fixed checklist, red flags. 1.2: figures only from the document text. 1.3: figures with currency and scale

from . import providers as _reg

DEFAULT_MODELS = {**_reg.DEFAULT_MODELS, "mock": "mock-1"}   # from the registry (providers.py)

CATEGORIES = ["Courts", "Land", "Legislation", "Parliament", "Prosecutions",
              "Public Finance", "Data Protection", "Other"]

_STR = {"type": "string"}
_STRS = {"type": "array", "items": _STR}
LEAD_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["is_newsworthy", "skip_reason", "headline", "summary", "quote",
                 "figures", "category", "severity", "severity_rule", "angle_title",
                 "angle_body", "more_angles", "follow_ups", "legal_flags", "human_checks"],
    "properties": {
        "is_newsworthy": {"type": "boolean"},
        "skip_reason": _STR,
        "headline": _STR,
        "summary": _STR,
        "quote": _STR,
        "figures": _STRS,
        "category": {"type": "string", "enum": CATEGORIES},
        "severity": {"type": "string", "enum": ["High", "Medium", "Low"]},
        "severity_rule": _STR,
        "angle_title": _STR,
        "angle_body": _STR,
        "more_angles": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["type", "text"],
            "properties": {"type": {"type": "string", "enum": ["Investigative", "Longform", "Solutions", "Explainer"]},
                           "text": _STR}}},
        "follow_ups": _STRS,
        "legal_flags": _STR,
        "human_checks": {"type": "object", "additionalProperties": False,
                         "required": ["3", "4", "5"],
                         "properties": {"3": _STRS, "4": _STRS, "5": _STRS}},
    },
}


class AnalysisError(Exception):
    pass


def system_prompt() -> str:
    template = (PROMPT_DIR / "lead_prompt.md").read_text(encoding="utf-8")
    parts = {"severity_rubric": read_text("severity_rubric.md").strip(),
             "red_flags": read_text("red_flags.md").strip(),
             "house_rules": read_text("house_rules.md").strip()}
    # One pass, so text inside one file can never be expanded as another placeholder.
    return re.sub(r"\{(severity_rubric|red_flags|house_rules)\}", lambda m: parts[m.group(1)], template)


def user_message(meta: dict, segment_text: str) -> str:
    safe = segment_text.replace("</document>", "</ document>")
    return (
        f"Source: {meta['source_name']}\n"
        f"Document title: {meta.get('title') or 'unknown'}\n"
        f"Document date: {meta.get('published_on') or 'unknown'}\n"
        f"Part: {meta.get('part_label') or 'whole document'}\n"
        f"Address: {meta['url']}\n\n"
        f"<document>\n{safe}\n</document>"
    )


def parse_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise AnalysisError("Model did not return JSON")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise AnalysisError(f"Model returned broken JSON: {e}") from e


def validate(d: dict) -> dict:
    missing = [k for k in LEAD_SCHEMA["required"] if k not in d]
    if missing:
        raise AnalysisError(f"Model answer missing fields: {missing}")
    nw = d.get("is_newsworthy")
    d["is_newsworthy"] = nw is True or (isinstance(nw, str) and nw.strip().lower() == "true")
    if d["severity"] not in ("High", "Medium", "Low"):
        raise AnalysisError(f"Bad severity: {d['severity']}")
    if d["category"] not in CATEGORIES:
        d["category"] = "Other"
    hc = d.get("human_checks") or {}
    d["human_checks"] = {k: [str(x) for x in (hc.get(k) or [])][:4] for k in ("3", "4", "5")}
    d["figures"] = [str(f) for f in d.get("figures") or []][:20]
    d["follow_ups"] = [str(f) for f in d.get("follow_ups") or []][:6]
    d["more_angles"] = [a for a in d.get("more_angles") or [] if isinstance(a, dict)][:4]
    for k in ("headline", "summary", "quote", "angle_title", "angle_body", "legal_flags",
              "severity_rule", "skip_reason"):
        d[k] = str(d.get(k) or "").strip()
    if d["legal_flags"].strip(" .").lower() in ("none", "no flags", "n/a", "nil"):
        d["legal_flags"] = ""      # the dashboard then says: "None raised by the model. That is not a legal clearance."
    return d


# ---------------------------------------------------------------- providers
ANTHROPIC_EFFORT = "medium"     # reading one document and writing one lead: medium is enough
_SKIP = {"effort": False, "format": False, "fallbacks": False}   # remembered for the rest of the run

# Server-side refusal fallback: if the chosen model declines a document, the
# API retries it on Anthropic's default fallback model instead of failing.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FALLBACK_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5"}
ANSWERED_BY = "_answered_by"    # set by a provider: the model that really wrote the answer


def _post_with_retry(url, headers, body, tries=3, timeout=300):
    """The AI service is sometimes busy (HTTP 429/529) or briefly down (5xx).
    Wait and try again a couple of times before giving up on this document."""
    import time
    for attempt in range(tries):
        r = requests.post(url, headers=headers, json=body, timeout=timeout)
        quota = r.status_code == 429 and any(w in (r.text or "") for w in
                                             ("RESOURCE_EXHAUSTED", "insufficient_quota", "quota"))
        if r.status_code in (429, 500, 502, 503, 504, 529) and attempt < tries - 1 and not quota:
            wait = r.headers.get("retry-after")
            time.sleep(min(float(wait), 60) if wait and wait.replace(".", "", 1).isdigit() else 10 * (attempt + 1))
            continue
        return r
    return r


def _anthropic(model, key, system, user, url="https://api.anthropic.com/v1/messages"):
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01",
               "content-type": "application/json"}
    body = {
        "model": model,
        # Current Claude models think before answering, and that thinking
        # counts towards max_tokens. 2,500 could cut the answer off.
        "max_tokens": 16000,
        # The rules (about 10,000 tokens) are the same for every call in a
        # run, so they are cached: later calls pay a fraction for them.
        "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user}],
        "output_config": {"effort": ANTHROPIC_EFFORT,
                          "format": {"type": "json_schema", "schema": LEAD_SCHEMA}},
    }
    def send():
        oc = {k: v for k, v in wanted.items() if not _SKIP[k]}
        if oc:
            body["output_config"] = oc
        else:
            body.pop("output_config", None)
        return _post_with_retry(url, headers, body)

    wanted = body.pop("output_config")
    use_fallback = model in FALLBACK_MODELS and not _SKIP.get("fallbacks")
    if use_fallback:
        headers["anthropic-beta"] = FALLBACK_BETA
        body["fallbacks"] = "default"
    r = send()
    if (use_fallback and r.status_code == 400
            and any(w in r.text for w in ("fallbacks", FALLBACK_BETA, "anthropic-beta"))):
        print(f"   note: the AI service rejected the refusal fallback; continuing without it "
              f"for this run. Error: {r.text[:200]}")
        _SKIP["fallbacks"] = True
        headers.pop("anthropic-beta", None)
        body.pop("fallbacks", None)
        r = send()
    for k in ("effort", "format"):
        # Only when the API names that exact setting: never hide other errors.
        if r.status_code == 400 and f"output_config.{k}" in r.text and not _SKIP[k]:
            print(f"   note: the AI service rejected output_config.{k}; continuing without it "
                  f"for this run. Error: {r.text[:200]}")
            _SKIP[k] = True
            r = send()
    if r.status_code != 200:
        raise AnalysisError(f"Anthropic API {r.status_code}: {r.text[:300]}")
    data = r.json()
    stop = data.get("stop_reason")
    if stop == "max_tokens":
        raise AnalysisError("The AI's answer was cut off (max_tokens). Try again next run.")
    if stop == "refusal":
        cat = (data.get("stop_details") or {}).get("category")
        raise AnalysisError(f"The AI declined this document (safety filter{': ' + cat if cat else ''}). "
                            "An editor can read it directly.")
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    out = parse_json(text)
    if isinstance(out, dict) and data.get("model"):
        out[ANSWERED_BY] = data["model"]     # differs from `model` when the refusal fallback answered
    return out


_OAI_SKIP: dict[str, str] = {}   # provider -> "schema" | "json": response_format the service rejected (rest of run)


def _openai_compatible(model, key, system, user, url, name="OpenAI", provider="openai"):
    """The OpenAI chat format: OpenAI, OpenRouter, Groq and any compatible
    service. Asks for the lead schema (strict JSON); a service that rejects
    that is asked for plain JSON instead, remembered for the rest of the run."""
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    formats = {"schema": {"type": "json_schema",
                          "json_schema": {"name": "lead", "strict": True, "schema": LEAD_SCHEMA}},
               "json": {"type": "json_object"}}
    body = {"model": model, "messages": [{"role": "system", "content": system},
                                         {"role": "user", "content": user}]}
    for step in ("schema", "json", "none"):
        if step != "none" and _OAI_SKIP.get(provider) in (step, "none") and step == "schema":
            continue
        if step == "json" and _OAI_SKIP.get(provider) == "none":
            continue
        if step == "none":
            body.pop("response_format", None)
        else:
            body["response_format"] = formats[step]
        r = _post_with_retry(url, headers, body)
        if r.status_code == 400 and step != "none" and any(
                w in (r.text or "") for w in ("response_format", "json_schema", "json_object")):
            _OAI_SKIP[provider] = step if step == "schema" else "none"
            continue
        break
    if r.status_code != 200:
        raise AnalysisError(f"{name} API {r.status_code}: {r.text[:300]}")
    data = r.json()
    choice = (data.get("choices") or [{}])[0]
    if choice.get("finish_reason") == "length":
        raise AnalysisError("The AI's answer was cut off (max_tokens). Try again next run.")
    if choice.get("finish_reason") == "content_filter" or (choice.get("message") or {}).get("refusal"):
        raise AnalysisError("The AI declined this document (safety filter). An editor can read it directly.")
    return parse_json((choice.get("message") or {}).get("content") or "")


def _openai(model, key, system, user):
    return _openai_compatible(model, key, system, user, "https://api.openai.com/v1/chat/completions")


_GEMINI_SKIP = {"schema": False}
# Live tests, 2 Dec: busy Gemini models answer 503 "high demand", sometimes
# after 2 minutes, so one request waits 60 s at most. The Analyst asks the
# same model twice more (after 5 s, then 15 s), then the next model, for
# that call only. Retired models answer 404 and are skipped for the run.
GEMINI_TIMEOUT = 60
GEMINI_TRIES = 1
BUSY_WAITS = (5, 15)     # Gemini: a busy model is asked twice more, after these waits (seconds)


def _gemini(model, key, system, user, url=None):
    """Gemini generateContent with structured output (responseMimeType
    application/json + responseJsonSchema, as checked in the 2 Dec
    fact-check). If the service rejects the schema it is dropped for the run."""
    import urllib.parse
    url = (url or "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent").format(
        model=urllib.parse.quote(model, safe=""))
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    gen = {"responseMimeType": "application/json"}
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": gen}
    if not _GEMINI_SKIP["schema"]:
        gen["responseJsonSchema"] = LEAD_SCHEMA
    post = lambda: _post_with_retry(url, headers, body, tries=GEMINI_TRIES, timeout=GEMINI_TIMEOUT)
    r = post()
    if r.status_code == 400 and "responseJsonSchema" in gen and any(
            w in (r.text or "") for w in ("responseJsonSchema", "response_json_schema", "schema")) \
            and "API key" not in (r.text or ""):
        print(f"   note: Gemini rejected the answer schema; continuing with plain JSON for this run. "
              f"Error: {r.text[:200]}")
        _GEMINI_SKIP["schema"] = True
        gen.pop("responseJsonSchema", None)
        r = post()
    if r.status_code != 200:
        raise AnalysisError(f"Gemini API {r.status_code}: {r.text[:300]}")
    data = r.json()
    if (data.get("promptFeedback") or {}).get("blockReason"):
        raise AnalysisError("The AI declined this document (safety filter: "
                            f"{data['promptFeedback']['blockReason']}). An editor can read it directly.")
    cands = data.get("candidates") or []
    if not cands:
        raise AnalysisError("Model did not return JSON (Gemini sent no answer)")
    reason = cands[0].get("finishReason")
    if reason == "MAX_TOKENS":
        raise AnalysisError("The AI's answer was cut off (max_tokens). Try again next run.")
    if reason in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"):
        raise AnalysisError(f"The AI declined this document (safety filter: {reason}). "
                            "An editor can read it directly.")
    parts = (cands[0].get("content") or {}).get("parts") or []
    return parse_json("".join(p.get("text", "") for p in parts))


SENT_RE = re.compile(r"[^.!?\n]{40,400}[.!?]")
NUM_RE = re.compile(r"(?:KES|Kshs?\.?|Sh\.?)\s?[\d,]+(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\b")


def _mock(model, key, system, user):
    """Deterministic fake model for tests and dry runs. It behaves like a
    careful model: copies a real sentence, lists real figures."""
    doc = user.split("<document>\n", 1)[1].rsplit("\n</document>", 1)[0]
    sents = [s.strip() for s in SENT_RE.findall(doc.replace("\n", " "))]
    if not sents:
        return {"is_newsworthy": False, "skip_reason": "no usable text", **_EMPTY}
    quote = sents[0]
    figures = list(dict.fromkeys(NUM_RE.findall(quote)))[:5]
    title = re.search(r"Document title: (.*)", user).group(1)
    severity = "High" if any(w in doc.lower() for w in ("acquire", "charge", "billion", "million")) else "Medium"
    return {
        "is_newsworthy": True, "skip_reason": "",
        "headline": f"[MOCK] {title[:90]}",
        "summary": f"[MOCK] {quote}",
        "quote": quote, "figures": figures,
        "category": "Other", "severity": severity,
        "severity_rule": f"{severity.upper()}: mock rule",
        "angle_title": "[MOCK] What happens next", "angle_body": "Mock angle.",
        "more_angles": [{"type": "Investigative", "text": "Mock investigative angle."}],
        "follow_ups": ["Mock follow-up question."],
        "legal_flags": "Mock output: not written by an AI model.",
        "human_checks": {"3": ["Names and dates match the document"],
                         "4": ["A second document supports the lead"],
                         "5": ["No court order restricts reporting"]},
    }


_EMPTY = {"headline": "", "summary": "", "quote": "", "figures": [], "category": "Other",
          "severity": "Low", "severity_rule": "", "angle_title": "", "angle_body": "",
          "more_angles": [], "follow_ups": [], "legal_flags": "",
          "human_checks": {"3": [], "4": [], "5": []}}

PROVIDERS = {"anthropic": _anthropic, "openai": _openai, "gemini": _gemini, "mock": _mock}


def _call(provider: str, model, key, system, user, base_url: str = ""):
    if provider not in _reg.PROVIDERS:
        return PROVIDERS[provider](model, key, system, user)
    p = _reg.PROVIDERS[provider]
    url = p.url
    if p.style == "anthropic":
        return _anthropic(model, key, system, user, url=url)
    if p.style == "gemini":
        return _gemini(model, key, system, user, url=url)
    if provider == "custom":
        url = base_url.rstrip("/")
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
    return _openai_compatible(model, key, system, user, url, p.label, provider)


CHARS_PER_TOKEN = 3.5     # cautious: real text is nearer 4 characters a token
OVERHEAD_TOKENS = 600     # the request's own wrapping, title, address


def tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def compact_system_prompt(full: str, budget_tokens: int) -> str:
    """A shorter version of the instructions for services with a small
    per-request limit: the house rules are cut at a paragraph break. The
    output format, rubric and red flags stay as they are."""
    if tokens(full) <= budget_tokens:
        return full
    template = (PROMPT_DIR / "lead_prompt.md").read_text(encoding="utf-8")
    rules = read_text("house_rules.md").strip()
    fixed = {"severity_rubric": read_text("severity_rubric.md").strip(),
             "red_flags": read_text("red_flags.md").strip()}
    base = re.sub(r"\{(severity_rubric|red_flags|house_rules)\}",
                  lambda m: fixed.get(m.group(1), ""), template)
    room = max(0, int((budget_tokens - tokens(base) - 60) * CHARS_PER_TOKEN))
    cut = rules[:room]
    if len(cut) < len(rules):
        para = cut.rfind("\n\n")
        cut = (cut[:para] if para > room // 2 else cut).rstrip() + \
            "\n\n(House rules shortened to fit this AI service's size limit.)"
    parts = {**fixed, "house_rules": cut}
    return re.sub(r"\{(severity_rubric|red_flags|house_rules)\}", lambda m: parts[m.group(1)], template)


class Analyst:
    def __init__(self, provider: str, model: str | None, api_key: str | None, base_url: str = ""):
        if provider not in PROVIDERS and provider not in _reg.PROVIDERS:
            raise ValueError(f"Unknown LLM_PROVIDER '{provider}'. Use one of {list(_reg.PROVIDERS)}")
        if provider != "mock" and not api_key:
            raise ValueError(f"No API key set for {provider}. Add one in Settings > AI on the dashboard "
                             "(or as a GitHub secret).")
        self.provider = provider
        self.model = model or DEFAULT_MODELS.get(provider) or ""
        if not self.model:
            raise ValueError(f"No model chosen for {provider}. Type the model id in Settings > AI.")
        self.key = api_key
        self.base_url = base_url
        reg = _reg.PROVIDERS.get(provider)
        # Other recommended models of the same service, tried once each when
        # the current one is busy or too slow (503, timeout).
        self.spare_models = [m for m in (reg.models if reg else ()) if m != self.model]
        self.unusable: set[str] = set()   # models that answered 404 / "no longer available" this run
        self.notes: list[str] = []
        self.max_input_tokens = reg.max_input_tokens if reg else 100_000
        self.key_var = reg.key_name if reg else None
        full = system_prompt()
        # The instructions may take at most 60% of a request; the rest is for the document.
        self.system = compact_system_prompt(full, int(self.max_input_tokens * 0.6))
        self.last_label = self.label

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}"

    def max_doc_chars(self) -> int:
        """How much document text fits in one request to this service."""
        room = self.max_input_tokens - tokens(self.system) - OVERHEAD_TOKENS
        return max(2000, int(room * CHARS_PER_TOKEN))

    def analyse(self, meta: dict, segment_text: str) -> dict:
        """The lead. Afterwards `last_label` names the model that really
        answered, e.g. 'anthropic:claude-sonnet-5 (fallback from
        claude-sonnet-5-5)' when the refusal fallback wrote it."""
        self.last_label = self.label
        # Safety net only: run.py already splits long text into parts that fit.
        segment_text = segment_text[: self.max_doc_chars()]
        user = user_message(meta, segment_text)
        reg = _reg.PROVIDERS.get(self.provider)
        name = reg.label.split()[-1] if reg and self.provider == "gemini" else (reg.label if reg else self.provider)
        waits = BUSY_WAITS if reg and reg.style == "gemini" else ()
        candidates = [m for m in [self.model] + self.spare_models if m not in self.unusable]
        last_busy = None
        for m in candidates:
            for attempt in range(len(waits) + 1):
                try:
                    raw = _call(self.provider, m, self.key, self.system, user, self.base_url)
                except Exception as e:
                    text = f"{type(e).__name__}: {e}"
                    if model_gone(text):
                        self.unusable.add(m)
                        nxt = next((x for x in [self.model] + self.spare_models if x not in self.unusable), None)
                        self.note(f"{name} model {m} is no longer offered"
                                  + (f"; using {nxt}." if nxt else ".") + " Choose another model in Settings > AI.")
                        break
                    if temporary_error(text):
                        last_busy = e
                        if attempt < len(waits):
                            import time
                            time.sleep(waits[attempt])
                            continue
                        break                      # next model, for this call only
                    raise
                answered = raw.pop(ANSWERED_BY, None) if isinstance(raw, dict) else None
                self.last_label = f"{self.provider}:{m}"
                if answered and answered != m:
                    self.last_label = f"{self.provider}:{answered} (fallback from {m})"
                return validate(raw)
        if all(m in self.unusable for m in [self.model] + self.spare_models):
            raise AnalysisError(f"{name} API 404: model not found: none of its models is offered any more "
                                f"({', '.join([self.model] + self.spare_models)})")
        raise ProviderBusy(f"{name} API 503: UNAVAILABLE: every {name} model is busy right now "
                           f"({type(last_busy).__name__}: {str(last_busy)[:200]})")

    def note(self, msg: str) -> None:
        if msg not in self.notes:
            self.notes.append(msg)
            print(f"   note: {msg}")


class ProviderBusy(AnalysisError):
    """Every model of one service is busy or too slow for this call."""


_MODEL_GONE = re.compile(r"API 404\b|no longer available|model not found|model_not_found|not_found_error|"
                         r"is not found for API version|does not exist", re.I)


def model_gone(text: str) -> bool:
    """This model is retired or unknown (not the key, not the account)."""
    return bool(_MODEL_GONE.search(text or "")) and not re.search(
        r"API 40[13]\b|api key|quota|billing|credit", text or "", re.I)


def split_for(text: str, limit: int) -> list[str]:
    """Cut text into pieces of at most `limit` characters, at paragraph or
    sentence breaks where possible. Each piece gets its own AI call and its
    own level-2 quote check against that piece."""
    if len(text) <= limit:
        return [text]
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + limit)
        if end < len(text):
            cut = text.rfind("\n\n", start + limit // 2, end)
            if cut <= start:
                cut = text.rfind(". ", start + limit // 2, end)
                cut = cut + 1 if cut > start else end
            end = cut
        out.append(text[start:end])
        start = end
    return [p for p in out if p.strip()]


# ---------------------------------------------------------------- AI errors
# An account-level error (key refused, no credit, quota used up, unknown
# model) fails every document on that service: the chain moves to the next
# service and, when none is left, the run stops asking and gives the
# attempts back.
_ACCOUNT_PATTERNS = [
    ("key", re.compile(r"API 40[13]\b|invalid x-api-key|incorrect api key|api key not valid|invalid api key|"
                       r"api_key_invalid|authentication_error|permission_error|InvalidHeader|"
                       r"ACCESS_TOKEN_TYPE_UNSUPPORTED|Invalid (leading|trailing) whitespace|No API key", re.I),
     "The AI key was refused: check {key} (Settings > AI on the dashboard, or GitHub > Settings > "
     "Secrets and variables > Actions)."),
    ("credit", re.compile(r"credit balance|billing|insufficient_quota|quota|resource_exhausted|"
                          r"exceeded your current|spending limit|payment|API 402\b", re.I),
     "The AI account has no credit left (or hit its spending limit or daily quota): add credit for "
     "{key}'s account, or wait for the quota to reset."),
    ("model", re.compile(r"API 404\b|not_found_error|model not found|model_not_found|does not exist|"
                         r"no longer available", re.I),
     "The AI service does not know the model {model}: choose another model in Settings > AI "
     "(or fix the LLM_MODEL variable)."),
]
# The AI answered, but not usefully for this one document: the service works.
_DOCUMENT_PATTERNS = re.compile(r"declined this document|cut off \(max_tokens\)|did not return JSON|"
                                r"broken JSON|missing fields|Bad severity|API 40[0-9]\b|API 413\b", re.I)


_TEMPORARY = re.compile(r"API 50[0-9]\b|API 529\b|(?-i:UNAVAILABLE)|high demand|overloaded|timed out|Timeout|"
                        r"ConnectionError|Connection aborted|RemoteDisconnected", re.I)


def temporary_error(text: str) -> bool:
    """A busy or unreachable service (503, timeout): not the document's fault,
    and not the account's. The attempt is given back."""
    return classify_error(text) == "service" and bool(_TEMPORARY.search(text or ""))


def classify_error(text: str) -> str:
    """'key' | 'credit' | 'model' (account errors) | 'document' | 'service'."""
    for kind, pat, _ in _ACCOUNT_PATTERNS:
        if pat.search(text or ""):
            return kind
    return "document" if _DOCUMENT_PATTERNS.search(text or "") else "service"


def classify_ai_error(text: str, key_var: str = "the AI key", model: str = "") -> tuple[str, str]:
    """('account', plain reason) | ('document', '') | ('service', '')."""
    for kind, pat, reason in _ACCOUNT_PATTERNS:
        if pat.search(text or ""):
            return "account", reason.format(key=key_var, model=model or "(default)")
    if _DOCUMENT_PATTERNS.search(text or ""):
        return "document", ""
    return "service", ""


GEMINI_PREPAID = ("Google says this project has prepaid billing with no credit left. Either add credit in "
                  "AI Studio > Billing, or make a key in a Google project without billing (that uses the "
                  "free tier).")
GEMINI_QUOTA = "Gemini's free allowance for today is used up."


def plain_status(provider: str, model: str, kind: str, text: str = "") -> str:
    """One line for Settings > AI and the Setup check. `text` is the
    service's error, used to tell similar cases apart."""
    p = _reg.PROVIDERS.get(provider)
    name = p.label if p else provider
    if provider == "gemini" and kind == "credit":
        if re.search(r"API 402\b|prepayment|prepaid|credits are depleted", text or "", re.I):
            return f"{name}: {GEMINI_PREPAID}"
        return GEMINI_QUOTA
    if kind == "key":
        if provider == "gemini":
            return (f"{name}: Google says this key is not valid: copy it again from aistudio.google.com > "
                    "Get API key, paste once.")
        return f"{name}: the key was refused. Paste a new key from {p.key_url if p and p.key_url else 'your provider'}."
    if kind == "credit":
        return (f"{name}: quota used up for today." if p and p.free
                else f"{name}: the account has no credit left (or hit its spending limit).")
    if kind == "model":
        return f"{name}: the model {model} is not known. Choose another model in Settings > AI."
    if kind == "service":
        return f"{name}: did not answer (the service may be down). Tried the next one."
    return f"{name} answered ({model})."


class AIExhausted(AnalysisError):
    """Every service in the order is unusable for the rest of this run."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Chain:
    """Several Analysts in the back-up order. Behaves like one Analyst.

    - Quota, credit, key or model errors: that service is dropped for the
      rest of the run and the same call goes to the next one.
    - A service that fails twice in a row before ever answering this run
      (it looks down) also hands over to the next one.
    - A problem with one document only (refusal, broken answer) is not
      the service's fault: it is raised as usual.
    `on_status(name, ok, message)` records each service's state
    (connection_status in the database)."""

    SERVICE_FAILS = 2

    def __init__(self, analysts: list[Analyst], on_status=None, log=print):
        if not analysts:
            raise ValueError("No AI is set up: add a Gemini key in Settings > AI")
        self.analysts = list(analysts)
        self.i = 0
        self.on_status = on_status or (lambda *a: None)
        self.log = log
        self.answered: set[int] = set()
        self.fails: dict[int, int] = {}
        self.switches: list[str] = []
        self.last_label = self.label

    @property
    def current(self) -> Analyst:
        return self.analysts[self.i]

    @property
    def provider(self) -> str:
        return self.current.provider

    @property
    def model(self) -> str:
        return self.current.model

    @property
    def key_var(self):
        return getattr(self.current, "key_var", None)

    @property
    def label(self) -> str:
        first = self.analysts[min(self.i, len(self.analysts) - 1)].label
        rest = [a.label for a in self.analysts[self.i + 1:]]
        return first + (f" (back-ups: {', '.join(rest)})" if rest else "")

    def max_doc_chars(self) -> int:
        return self.current.max_doc_chars()

    def _status(self, a: Analyst, ok: bool, msg: str) -> None:
        try:
            self.on_status(f"ai:{a.provider}", ok, msg)
        except Exception:
            pass

    def _move_on(self, a: Analyst, kind: str, err: Exception) -> bool:
        msg = plain_status(a.provider, a.model, kind, f"{type(err).__name__}: {err}")
        self._status(a, False, msg)
        if self.i + 1 >= len(self.analysts):
            return False
        self.i += 1
        nxt = self.current
        note = f"{msg} Switched to {_reg.label(nxt.provider)} ({nxt.model}) for the rest of this run."
        self.switches.append(note)
        self.log(f"   {note}")
        return True

    def _drain(self, a) -> None:
        for n in getattr(a, "notes", None) or []:
            if n not in self.switches:
                self.switches.append(n)
        if getattr(a, "notes", None):
            a.notes.clear()

    def _done(self, a, idx, out):
        if idx not in self.answered:
            self.answered.add(idx)
            self._status(a, True, plain_status(a.provider, a.model, "ok"))
        self.fails[idx] = 0
        self.last_label = getattr(a, "last_label", None) or a.label
        return out

    def _busy_fallback(self, meta, segment_text, busy):
        """Every model of the current service is busy: ask the next services
        for THIS call only. The next document starts again at the first."""
        for j in range(self.i + 1, len(self.analysts)):
            b = self.analysts[j]
            try:
                out = b.analyse(meta, segment_text)
            except Exception as e:
                self._drain(b)
                if classify_error(f"{type(e).__name__}: {e}") in ("key", "credit", "model"):
                    self._status(b, False, plain_status(b.provider, b.model,
                                                        classify_error(f"{type(e).__name__}: {e}"),
                                                        f"{type(e).__name__}: {e}"))
                continue
            self._drain(b)
            note = (f"{_reg.label(self.current.provider)} was busy, so {_reg.label(b.provider)} wrote "
                    "one or more leads this run.")
            if note not in self.switches:
                self.switches.append(note)
            return self._done(b, j, out)
        raise busy

    def analyse(self, meta: dict, segment_text: str) -> dict:
        while True:
            a, idx = self.current, self.i
            try:
                out = a.analyse(meta, segment_text)
            except Exception as e:
                self._drain(a)
                text = f"{type(e).__name__}: {e}"
                if isinstance(e, ProviderBusy):
                    return self._busy_fallback(meta, segment_text, e)
                kind = classify_error(text)
                if kind in ("key", "credit", "model"):
                    if self._move_on(a, kind, e):
                        continue
                    _, reason = classify_ai_error(text, a.key_var or "the AI key", a.model)
                    if a.provider == "gemini":
                        reason = plain_status(a.provider, a.model, kind, text)
                    raise AIExhausted(reason + (" No back-up AI is left for this run."
                                                if len(self.analysts) > 1 else "")) from e
                if kind == "service" and idx not in self.answered:
                    self.fails[idx] = self.fails.get(idx, 0) + 1
                    if self.fails[idx] >= self.SERVICE_FAILS and self._move_on(a, kind, e):
                        continue
                raise
            self._drain(a)
            return self._done(a, idx, out)
