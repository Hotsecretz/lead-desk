"""The AI services Lead Desk can use, and how it picks between them.

Each provider is one entry in PROVIDERS. Adding a service later is one more
entry here (plus a test). The same data feeds:
  - the pipeline (analyse.py builds the request from `style` and `url`),
  - the dashboard's Settings > AI card (the pipeline copies this list into
    the table public.ai_providers on every run; schema.sql seeds it too),
  - the Setup check, and the guide's table (`python -m databaiz.providers`).

Which provider is used, in order of precedence:
  1. Settings > AI on the dashboard (app_settings 'ai.provider_order'),
  2. the GitHub variable LLM_PROVIDER,
  3. every provider that has a key, in the order of PROVIDERS below.
A provider without a key is skipped with a note. Keys pasted in Settings
win over GitHub Secrets with the same name.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    key_name: str            # the secret's name, in Settings or GitHub Secrets
    key_url: str             # where to get a key
    models: tuple[str, ...]  # recommended models, first = default
    free: bool               # has a free tier that Lead Desk can live on
    max_input_tokens: int    # per request, prompt + document (kept well inside the service's limit)
    daily_calls: int         # safe AI calls per run by default
    style: str               # request shape: anthropic | gemini | openai
    url: str = ""            # API address ("" = typed in Settings, for 'custom')
    notes: str = ""

    @property
    def default_model(self) -> str:
        return self.models[0] if self.models else ""


# Order = the automatic back-up order when nothing is chosen in Settings.
# Model ids and addresses: logs/V1-fact-check.md (2 Dec 2026). Gemini ids and order from live calls
# on 2 Dec: 3.5-flash-lite and flash-lite-latest answered; 3.5/3.6-flash were often busy (503);
# the 2.5 models answer 404 "no longer available to new users".
PROVIDERS: dict[str, Provider] = {p.id: p for p in [
    Provider(
        id="gemini", label="Google Gemini", key_name="GEMINI_API_KEY",
        key_url="https://aistudio.google.com/apikey",
        models=("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.5-flash", "gemini-3.6-flash"),
        free=True,
        max_input_tokens=60_000, daily_calls=20, style="gemini",
        url="https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        notes="Free key, no card. Google may let staff read what you send on the free plan, "
              "so it suits public documents only. Daily limits are shown in Google AI Studio."),
    Provider(
        id="anthropic", label="Anthropic Claude", key_name="ANTHROPIC_API_KEY",
        key_url="https://platform.claude.com/settings/keys",
        models=("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"), free=False,
        max_input_tokens=100_000, daily_calls=40, style="anthropic",
        url="https://api.anthropic.com/v1/messages",
        notes="Paid: minimum top-up USD 5. Haiku 5.5 costs about USD 3 to 5 a month at full use. "
              "Set a monthly spend limit in the Claude Console."),
    Provider(
        id="openai", label="OpenAI", key_name="OPENAI_API_KEY",
        key_url="https://platform.openai.com/api-keys",
        models=("gpt-6-luna", "gpt-5-nano"), free=False,
        max_input_tokens=100_000, daily_calls=40, style="openai",
        url="https://api.openai.com/v1/chat/completions",
        notes="Paid: minimum top-up USD 5. Switch off auto-reload in billing settings."),
    Provider(
        id="openrouter", label="OpenRouter", key_name="OPENROUTER_API_KEY",
        key_url="https://openrouter.ai/settings/keys",
        models=("openai/gpt-5-nano",), free=False,
        max_input_tokens=30_000, daily_calls=40, style="openai",
        url="https://openrouter.ai/api/v1/chat/completions",
        notes="One key for many companies' models. Type any model id from openrouter.ai/models. "
              "Ids ending :free cost nothing but allow about 50 requests a day."),
    Provider(
        id="groq", label="Groq", key_name="GROQ_API_KEY",
        key_url="https://console.groq.com/keys",
        models=("openai/gpt-oss-120b", "openai/gpt-oss-20b"), free=True,
        max_input_tokens=6_000, daily_calls=20, style="openai",
        url="https://api.groq.com/openai/v1/chat/completions",
        notes="Free tier is small (about 8,000 tokens a minute), so long documents are sent in "
              "several parts with shorter instructions. Best as a back-up."),
    Provider(
        id="custom", label="Other (OpenAI-compatible)", key_name="CUSTOM_AI_KEY",
        key_url="",
        models=(), free=False,
        max_input_tokens=30_000, daily_calls=40, style="openai",
        url="",
        notes="Any service that speaks the OpenAI chat format: type its address (base URL), "
              "the key and the model id in Settings."),
]}

KEY_NAMES = {p.key_name: p.id for p in PROVIDERS.values()}
AI_KEY_VARS = {p.id: p.key_name for p in PROVIDERS.values()}
DEFAULT_MODELS = {p.id: p.default_model for p in PROVIDERS.values()}
DEFAULT_CALLS_FREE = 20      # per run, when the first provider is a free tier
DEFAULT_CALLS_PAID = 40


def label(pid: str) -> str:
    p = PROVIDERS.get(pid)
    return p.label if p else pid


# ---------------------------------------------------------------- choosing
@dataclass
class Choice:
    """One provider ready to use."""
    id: str
    model: str
    key: str
    key_from: str            # "Settings" | "GitHub"
    base_url: str = ""       # custom only

    @property
    def provider(self) -> Provider:
        return PROVIDERS[self.id]


@dataclass
class Plan:
    chosen: list[Choice] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)       # plain lines: skipped providers, unknown names
    order_from: str = "automatic"                         # "Settings" | "GitHub" | "automatic"

    @property
    def first_is_free(self) -> bool:
        return bool(self.chosen) and self.chosen[0].provider.free

    def describe(self) -> str:
        if not self.chosen:
            return "No AI is set up."
        parts = [f"{label(c.id)} ({c.model}, key from {c.key_from})" for c in self.chosen]
        return parts[0] + (", then " + ", then ".join(parts[1:]) if parts[1:] else "")


def _clean_list(v) -> list[str]:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = [x for x in v.replace(";", ",").split(",")]
    if not isinstance(v, list):
        return []
    return [str(x).strip().lower() for x in v if str(x).strip()]


def _models_setting(v) -> dict:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return {}
    return {str(k).lower(): str(m).strip() for k, m in v.items() if str(m).strip()} if isinstance(v, dict) else {}


def plan(env: dict, settings: dict | None = None, secrets: dict | None = None) -> Plan:
    """Work out which providers to use, in which order, with which model
    and key. `env` = environment (GitHub), `settings` = app_settings
    (dashboard), `secrets` = private.secrets (dashboard). Dashboard wins."""
    settings, secrets = settings or {}, secrets or {}
    get = lambda k: (str(env.get(k) or "")).strip()
    out = Plan()

    def key_for(p: Provider) -> tuple[str, str]:
        v = (secrets.get(p.key_name) or "").strip()
        if v:
            return v, "Settings"
        v = get(p.key_name)
        return (v, "GitHub") if v else ("", "")

    order_setting = _clean_list(settings.get("ai.provider_order"))
    env_provider = get("LLM_PROVIDER").lower()
    if order_setting:
        wanted, out.order_from = order_setting, "Settings"
    elif env_provider:
        wanted, out.order_from = [env_provider], "GitHub"
    else:
        wanted = []
    for w in wanted:
        if w not in PROVIDERS and w != "mock":
            out.notes.append(f"'{w}' is not an AI service Lead Desk knows (known: {', '.join(PROVIDERS)}). Skipped.")
    # The chosen ones first, then every other provider that has a key: a key
    # pasted for a provider that is not in the order still works as a back-up.
    ids = [w for w in dict.fromkeys(wanted) if w in PROVIDERS]
    ids += [pid for pid in PROVIDERS if pid not in ids]

    models = _models_setting(settings.get("ai.models"))
    env_model = get("LLM_MODEL")
    env_model_for = env_provider or None
    base_custom = (str(settings.get("ai.custom_base_url") or "").strip() or get("CUSTOM_AI_BASE_URL"))
    for pid in ids:
        p = PROVIDERS[pid]
        key, src = key_for(p)
        if not key:
            if pid in wanted:
                out.notes.append(f"{p.label} is in the AI order but has no key ({p.key_name}). Skipped.")
            continue
        model = models.get(pid) or ""
        if not model and env_model and (env_model_for == pid or (env_model_for is None and not out.chosen)):
            model = env_model
        model = model or p.default_model
        if pid == "custom":
            if str(settings.get("ai.custom_base_url") or "").strip() and src != "Settings":
                out.notes.append("The address of the 'Other' AI service was changed in Settings, so the key "
                                 "saved in GitHub is not used: paste the key in Settings > AI too. Skipped.")
                continue
            if not base_custom.startswith("https://") and not base_custom.startswith("http://127.0.0.1") \
                    and not base_custom.startswith("http://localhost"):
                out.notes.append("Other (OpenAI-compatible) has a key but no https:// address. Skipped.")
                continue
            if not model:
                out.notes.append("Other (OpenAI-compatible) has a key but no model id. Skipped.")
                continue
        out.chosen.append(Choice(pid, model, key, src, base_custom if pid == "custom" else ""))
    return out


def calls_cap(p: Plan, env: dict, explicit: int | None = None) -> int:
    """AI calls allowed this run. --max-ai-calls wins, then Settings
    'ai.max_calls_per_run' (already in env as MAX_AI_CALLS_PER_RUN when set
    on the dashboard), then the GitHub variable, then a safe default: 20 when
    the first provider is a free tier, else 40."""
    if explicit:
        return max(1, explicit)
    raw = str(env.get("MAX_AI_CALLS_PER_RUN") or "").strip()
    try:
        n = int(float(raw))
        if n >= 1:
            return min(n, 1000)
    except ValueError:
        pass
    if p.chosen:
        return p.chosen[0].provider.daily_calls if p.first_is_free else DEFAULT_CALLS_PAID
    return DEFAULT_CALLS_PAID


# ---------------------------------------------------------------- shared data
def registry_rows() -> list[dict]:
    """What public.ai_providers holds (the dashboard reads it)."""
    return [{"id": p.id, "label": p.label, "key_name": p.key_name, "key_url": p.key_url,
             "models": list(p.models), "free": p.free, "notes": p.notes, "position": i}
            for i, p in enumerate(PROVIDERS.values(), 1)]


def markdown_table() -> str:
    """The guide's table 'Choosing or switching your AI'."""
    out = ["| AI service | Key name | Get a key | Default model | Free? | Notes |",
           "|---|---|---|---|---|---|"]
    for p in PROVIDERS.values():
        out.append(f"| {p.label} | `{p.key_name}` | {p.key_url or 'from your provider'} | "
                   f"{('`' + p.default_model + '`') if p.default_model else 'you type it'} | "
                   f"{'Yes (free tier)' if p.free else 'No (paid)'} | {p.notes} |")
    return "\n".join(out) + "\n"


def schema_seed_sql() -> str:
    """The insert in supabase/schema.sql (a test checks they agree)."""
    def lit(s):
        return "'" + str(s).replace("'", "''") + "'"
    rows = []
    for r in registry_rows():
        rows.append(f"  ({lit(r['id'])}, {lit(r['label'])}, {lit(r['key_name'])}, {lit(r['key_url'])}, "
                    f"{lit(json.dumps(r['models']))}::jsonb, {str(r['free']).lower()}, {lit(r['notes'])}, "
                    f"{r['position']})")
    return ",\n".join(rows)


if __name__ == "__main__":       # python -m databaiz.providers [--sql]
    sys.stdout.write(schema_seed_sql() + "\n" if "--sql" in sys.argv else markdown_table())
