"""Step 6 - STORE: everything goes into the database.

The pipeline connects with DATABASE_URL (the Supabase "Session pooler"
connection string). That login can write every table. The dashboard never
sees this password; editors use their own sign-in, limited by RLS.
"""
from __future__ import annotations

import datetime as dt
import json

import psycopg
from psycopg.rows import dict_row

from .config import Source


class Store:
    def __init__(self, database_url: str):
        self.conn = psycopg.connect(database_url, row_factory=dict_row, autocommit=True,
                                    prepare_threshold=None)   # None: works with poolers

    def close(self):
        self.conn.close()

    # ---- sources --------------------------------------------------------
    def sync_sources(self, sources: list[Source]) -> None:
        with self.conn.cursor() as cur:
            for s in sources:
                cur.execute(
                    """insert into public.sources (id, name, short_name, kind, url, enabled)
                       values (%s,%s,%s,%s,%s,%s)
                       on conflict (id) do update set name=excluded.name,
                         short_name=excluded.short_name, kind=excluded.kind,
                         url=excluded.url, enabled=excluded.enabled""",
                    (s.id, s.name, s.short_name, s.kind, s.url, s.enabled))

    def source_checked(self, source_id: str, status: str, new_count: int, error: str | None):
        with self.conn.cursor() as cur:
            cur.execute(
                """update public.sources set last_checked_at = now(), last_status = %s,
                     last_new_count = %s, last_error = %s,
                     last_new_at = case when %s > 0 then now() else last_new_at end
                   where id = %s""",
                (status, new_count, error, new_count, source_id))

    def stale_status(self, source_id: str, days: int = 2) -> str:
        """'stale' if nothing new for `days` days, else 'ok'."""
        with self.conn.cursor() as cur:
            cur.execute("select last_new_at from public.sources where id=%s", (source_id,))
            row = cur.fetchone()
        last = row and row["last_new_at"]
        if last is None:
            # Never found anything new. Fine on the very first check; after
            # that it means the source is not giving us documents.
            cur2 = self.conn.cursor()
            cur2.execute("select last_checked_at from public.sources where id=%s", (source_id,))
            checked = cur2.fetchone()
            return "stale" if checked and checked["last_checked_at"] else "ok"
        return "stale" if (dt.datetime.now(dt.timezone.utc) - last).days >= days else "ok"

    # ---- documents ------------------------------------------------------
    def known_urls(self, urls: list[str]) -> set[str]:
        if not urls:
            return set()
        with self.conn.cursor() as cur:
            # Finished documents are "known". Unfinished or failed ones are tried
            # again, up to 3 attempts, so a bad day does not lose them for ever.
            cur.execute("""select url from public.documents where url = any(%s)
                           and (status in ('analysed', 'skipped') or attempts >= 3)""", (urls,))
            return {r["url"] for r in cur.fetchall()}

    def add_document(self, source_id, url, title, published_on, ex, manual=False,
                     status="new", error=None, max_chars=200_000) -> int:
        with self.conn.cursor() as cur:
            cur.execute(
                """insert into public.documents (source_id, url, file_url, title, published_on,
                     sha256, content_type, bytes, extraction, text, status, error, manual)
                   values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   on conflict (url) do update set
                     file_url = excluded.file_url, title = excluded.title,
                     published_on = excluded.published_on, fetched_at = now(),
                     sha256 = excluded.sha256, content_type = excluded.content_type,
                     bytes = excluded.bytes, extraction = excluded.extraction, text = excluded.text,
                     status = excluded.status, error = excluded.error,
                     attempts = public.documents.attempts + 1
                   returning id""",
                (source_id, url, ex.file_url if ex else None, title, published_on,
                 ex.sha256 if ex else None, ex.content_type if ex else None,
                 ex.bytes if ex else None, ex.method if ex else "none",
                 (ex.text[:max_chars] if ex else None), status, error, manual))
            return cur.fetchone()["id"]

    def document_state(self, doc_id: int) -> dict | None:
        with self.conn.cursor() as cur:
            cur.execute("select id, status, error, attempts from public.documents where id=%s", (doc_id,))
            return cur.fetchone()

    def finished_document(self, url: str) -> int | None:
        """Id of a document at this address that is already analysed, or
        skipped for a reason an editor cannot change (e.g. a scanned PDF).
        A document skipped only because no triage keyword matched is NOT
        finished for an editor: they pasted it because they want it read."""
        with self.conn.cursor() as cur:
            cur.execute("""select id from public.documents where url=%s
                           and (status = 'analysed'
                                or (status = 'skipped' and coalesce(error, '') not like 'No triage%%'))""",
                        (url,))
            row = cur.fetchone()
            return row["id"] if row else None

    def existing_parts(self, doc_id: int) -> set[str]:
        """Parts of a document that already have a lead (so a retry skips them)."""
        with self.conn.cursor() as cur:
            cur.execute("select part_label from public.leads where document_id=%s", (doc_id,))
            return {r["part_label"] for r in cur.fetchall()}

    def refund_attempt(self, doc_id: int) -> None:
        """Stopping because the AI budget ran out is not a failed attempt."""
        with self.conn.cursor() as cur:
            cur.execute("update public.documents set attempts = greatest(attempts - 1, 0) where id=%s",
                        (doc_id,))

    def submission_try_again(self, sub_id: int) -> int:
        """Count a run where the link's site could not be reached; returns the count."""
        with self.conn.cursor() as cur:
            cur.execute("""update public.manual_submissions set attempts = attempts + 1
                           where id=%s returning attempts""", (sub_id,))
            return cur.fetchone()["attempts"]

    def set_document_status(self, doc_id: int, status: str, error: str | None = None):
        with self.conn.cursor() as cur:
            cur.execute("update public.documents set status=%s, error=%s where id=%s",
                        (status, error, doc_id))

    # ---- leads ----------------------------------------------------------
    def add_lead(self, doc_id: int, part_label: str | None, lead: dict, checks: dict,
                 model: str, prompt_version: str, rules_sha: str) -> int | None:
        with self.conn.cursor() as cur:
            cur.execute(
                """insert into public.leads (document_id, part_label, headline, summary, quote,
                     quote_verified, figures_checked, figures_ok, category, severity, severity_rule,
                     angle_title, angle_body, more_angles, follow_ups, legal_flags, human_checks,
                     model, prompt_version, rules_sha256, raw)
                   values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   on conflict (document_id, part_label) do nothing
                   returning id""",
                (doc_id, part_label or "", lead["headline"], lead["summary"], lead["quote"],
                 checks["quote_verified"], json.dumps(checks["figures_checked"]),
                 checks["figures_ok"], lead["category"], lead["severity"], lead["severity_rule"],
                 lead["angle_title"], lead["angle_body"], json.dumps(lead["more_angles"]),
                 json.dumps(lead["follow_ups"]), lead["legal_flags"],
                 json.dumps(lead["human_checks"]), model, prompt_version, rules_sha,
                 json.dumps({**lead, "_checks": checks})))
            row = cur.fetchone()
            return row["id"] if row else None

    # ---- manual submissions --------------------------------------------
    def pending_submissions(self) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute("""select id, url, editor_email from public.manual_submissions
                           where processed_at is null order by created_at limit 20""")
            return cur.fetchall()

    def submission_done(self, sub_id: int, doc_id: int | None, error: str | None):
        with self.conn.cursor() as cur:
            cur.execute("""update public.manual_submissions
                           set processed_at = now(), document_id = %s, error = %s where id = %s""",
                        (doc_id, error, sub_id))

    # ---- runs -----------------------------------------------------------
    def start_run(self, model: str) -> int:
        with self.conn.cursor() as cur:
            cur.execute("insert into public.runs (model) values (%s) returning id", (model,))
            return cur.fetchone()["id"]

    def finish_run(self, run_id: int, status: str, docs: int, leads: int, notes: list[str]):
        with self.conn.cursor() as cur:
            cur.execute("""update public.runs set finished_at = now(), status=%s, docs_new=%s,
                           leads_new=%s, notes=%s where id=%s""",
                        (status, docs, leads, json.dumps(notes), run_id))

    def add_run_notes(self, run_id: int, notes: list[str]):
        """Add notes after the run finished (e.g. what notify.py sent)."""
        if not notes:
            return
        with self.conn.cursor() as cur:
            cur.execute("update public.runs set notes = notes || %s::jsonb where id=%s",
                        (json.dumps(notes), run_id))

    # ---- notifications (used by notify.py) --------------------------------
    def leads_to_notify(self, days: int = 3) -> list[dict]:
        """Leads from the last `days` days only, so switching notifications
        on never sends the whole history. Who already has which lead is in
        lead_deliveries (see deliveries()). A lead marked notified before
        lead_deliveries existed (notified_at set, no delivery rows) went out
        under the old rules and is not sent again."""
        with self.conn.cursor() as cur:
            cur.execute("""select l.id, l.headline, l.summary, l.severity, l.category, l.created_at,
                                  s.short_name as source_short_name, s.name as source_name
                           from public.leads l
                           join public.documents d on d.id = l.document_id
                           join public.sources s on s.id = d.source_id
                           where l.created_at > now() - make_interval(days => %s)
                             and (l.notified_at is null
                                  or exists (select 1 from public.lead_deliveries x where x.lead_id = l.id))
                           order by l.id""", (days,))
            return cur.fetchall()

    def notification_recipients(self) -> list[dict]:
        """Every editor with their choices (defaults when they never chose)."""
        with self.conn.cursor() as cur:
            cur.execute("""select e.email,
                                  coalesce(p.email_digest, true)   as email_digest,
                                  coalesce(p.push, true)           as push,
                                  coalesce(p.min_severity, 'Low')  as min_severity,
                                  coalesce(p.source_alerts, false) as source_alerts
                           from public.editors e
                           left join public.notification_prefs p on p.editor_email = e.email
                           order by e.email""")
            return cur.fetchall()

    def push_targets(self) -> list[dict]:
        """Devices of current editors who allow push."""
        with self.conn.cursor() as cur:
            cur.execute("""select s.id, s.editor_email, s.endpoint, s.p256dh, s.auth,
                                  coalesce(p.min_severity, 'Low') as min_severity
                           from public.push_subscriptions s
                           join public.editors e on e.email = s.editor_email
                           left join public.notification_prefs p on p.editor_email = s.editor_email
                           where coalesce(p.push, true)
                           order by s.id""")
            return cur.fetchall()

    def push_succeeded(self, sub_id: int):
        with self.conn.cursor() as cur:
            cur.execute("update public.push_subscriptions set last_ok_at = now(), failures = 0 where id=%s",
                        (sub_id,))

    def push_failed(self, sub_id: int):
        with self.conn.cursor() as cur:
            cur.execute("update public.push_subscriptions set failures = failures + 1 where id=%s", (sub_id,))

    def delete_push_subscription(self, sub_id: int):
        with self.conn.cursor() as cur:
            cur.execute("delete from public.push_subscriptions where id=%s", (sub_id,))

    def deliveries(self, lead_ids: list[int]) -> set[tuple]:
        """{(lead_id, channel, recipient)} already delivered for these leads."""
        if not lead_ids:
            return set()
        with self.conn.cursor() as cur:
            cur.execute("""select lead_id, channel, recipient from public.lead_deliveries
                           where lead_id = any(%s)""", (list(lead_ids),))
            return {(r["lead_id"], r["channel"], r["recipient"]) for r in cur.fetchall()}

    def record_delivery(self, channel: str, recipient: str, lead_ids: list[int]):
        """These leads reached this person (or chat) on this channel. Called
        right after each successful send. notified_at keeps the time a lead
        was first delivered to anyone."""
        if not lead_ids:
            return
        with self.conn.cursor() as cur:
            cur.execute("""insert into public.lead_deliveries (lead_id, channel, recipient)
                           select unnest(%s::bigint[]), %s, %s
                           on conflict do nothing""", (list(lead_ids), channel, recipient))
            cur.execute("""update public.leads set notified_at = now()
                           where id = any(%s) and notified_at is null""", (list(lead_ids),))

    def mark_notified(self, lead_ids: list[int]):
        with self.conn.cursor() as cur:
            cur.execute("""update public.leads set notified_at = now()
                           where id = any(%s) and notified_at is null""", (list(lead_ids),))

    def log_notification(self, run_id, channel: str, recipient: str | None, lead_count: int,
                         status: str, error: str | None = None):
        """One row per send. `recipient` must already be masked."""
        with self.conn.cursor() as cur:
            cur.execute("""insert into public.notifications_log (run_id, channel, recipient, lead_count, status, error)
                           values (%s,%s,%s,%s,%s,%s)""",
                        (run_id or None, channel, recipient, lead_count, status, error))

    # ---- dashboard settings (Settings page, admins) ------------------------
    def _has(self, regclass: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("select to_regclass(%s) is not null as ok", (regclass,))
            return bool(cur.fetchone()["ok"])

    def dashboard_settings(self) -> tuple[dict, dict]:
        """(app_settings {key: value}, private.secrets {name: value}).
        Empty on a database from before 4 Dec 2026 (schema not re-run)."""
        settings, secrets = {}, {}
        with self.conn.cursor() as cur:
            if self._has("public.app_settings"):
                cur.execute("select key, value from public.app_settings")
                settings = {r["key"]: r["value"] for r in cur.fetchall() if r["value"] is not None}
            if self._has("private.secrets"):
                cur.execute("select name, value from private.secrets")
                secrets = {r["name"]: r["value"] for r in cur.fetchall() if r["value"]}
        return settings, secrets

    def set_connection_status(self, name: str, ok: bool, message: str) -> None:
        """One line per service for Settings (admins read it)."""
        if not self._has("public.connection_status"):
            return
        with self.conn.cursor() as cur:
            cur.execute("""insert into public.connection_status (name, ok, message, checked_at)
                           values (%s, %s, %s, now())
                           on conflict (name) do update set ok = excluded.ok, message = excluded.message,
                             checked_at = excluded.checked_at""", (name, ok, (message or "")[:500]))

    def sync_ai_providers(self, rows: list[dict]) -> None:
        """Copy the provider list (providers.py) into public.ai_providers,
        so the dashboard's AI card always matches the pipeline."""
        if not self._has("public.ai_providers"):
            return
        with self.conn.cursor() as cur:
            for r in rows:
                cur.execute("""insert into public.ai_providers (id, label, key_name, key_url, models, free, notes, position)
                               values (%s,%s,%s,%s,%s::jsonb,%s,%s,%s)
                               on conflict (id) do update set label = excluded.label, key_name = excluded.key_name,
                                 key_url = excluded.key_url, models = excluded.models, free = excluded.free,
                                 notes = excluded.notes, position = excluded.position""",
                            (r["id"], r["label"], r["key_name"], r["key_url"], json.dumps(r["models"]),
                             r["free"], r["notes"], r["position"]))
            cur.execute("delete from public.ai_providers where not (id = any(%s))", ([r["id"] for r in rows],))

    # ---- testers (Settings > Testers and editors) --------------------------
    def pending_invites(self) -> list[dict]:
        if not self._has("public.editor_invites"):
            return []
        with self.conn.cursor() as cur:
            cur.execute("""select i.id, i.email, i.name from public.editor_invites i
                           where i.processed_at is null
                             and exists (select 1 from public.editors e where e.email = i.email)
                           order by i.id""")
            return cur.fetchall()

    def invite_waiting(self, invite_id: int, error: str) -> None:
        """Still pending, with the plain reason the card shows."""
        with self.conn.cursor() as cur:
            cur.execute("update public.editor_invites set error = %s where id = %s", (error[:500], invite_id))

    def invite_done(self, invite_id: int, outcome: str, error: str | None = None) -> None:
        """outcome: 'sent' (login made, email sent) or 'existing' (they already had a login)."""
        with self.conn.cursor() as cur:
            cur.execute("""update public.editor_invites set processed_at = now(), outcome = %s, error = %s
                           where id = %s""", (outcome, error, invite_id))

    def auth_user(self, email: str) -> dict | None:
        """id and last sign-in of the Supabase login with this email."""
        with self.conn.cursor() as cur:
            cur.execute("""select id::text as id, last_sign_in_at from auth.users
                           where lower(email) = %s order by created_at nulls last limit 1"""
                        if self._has_col("auth", "users", "created_at") else
                        """select id::text as id, last_sign_in_at from auth.users where lower(email) = %s limit 1""",
                        (email.lower(),))
            return cur.fetchone()

    def _has_col(self, schema: str, table: str, col: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("""select 1 from information_schema.columns
                           where table_schema=%s and table_name=%s and column_name=%s""", (schema, table, col))
            return cur.fetchone() is not None

    def login_deletions(self) -> list[dict]:
        if not self._has("private.login_deletions"):
            return []
        with self.conn.cursor() as cur:
            cur.execute("""select d.email,
                                  (select u.id::text from auth.users u where lower(u.email) = d.email limit 1) as user_id
                           from private.login_deletions d
                           where not exists (select 1 from public.editors e where e.email = d.email)
                           order by d.requested_at""")
            return cur.fetchall()

    def login_deleted(self, email: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("delete from private.login_deletions where email = %s", (email,))

    def login_deletion_failed(self, email: str, error: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("update private.login_deletions set error = %s where email = %s", (error[:500], email))
