-- =====================================================================
-- Lead Desk database schema (Supabase / PostgreSQL 15+)
--
-- HOW TO USE: open your Supabase project -> SQL Editor -> New query,
-- paste this whole file, press Run. It is safe to run more than once.
--
-- WHAT IT CREATES
--   editors              who is allowed to see the dashboard
--   sources              the sites the pipeline watches, and their health
--   documents            every document fetched, with a fingerprint (sha256)
--   leads                the AI-written story leads, one per document/notice
--   decisions            every Docket / Hold / Dismiss / Assign, with who and when
--   checks               every tick on the fact-check ladder, with who and when
--   manual_submissions   links editors paste into "Add a document by link"
--   runs                 a log of every pipeline run
--   lead_feed (view)     what the dashboard reads: lead + document + latest status
--   notification_prefs   each editor's choice: email digest, push, lowest severity
--   push_subscriptions   the browsers and phones that get push notifications
--   notifications_log    what was sent after each run (addresses masked)
--   app_meta             the schema version, so the setup check can see it is current
--   app_settings         Settings chosen by an admin on the dashboard (AI order, email, ...)
--   ai_providers         the AI services Lead Desk can use (from providers.py)
--   connection_status    what each service said when last used
--   editor_invites       testers added in Settings, waiting for their login
--   private.secrets      keys pasted in Settings: never readable from the dashboard
--
-- WHO CAN DO WHAT
--   The pipeline connects with the database password (DATABASE_URL) and
--   can write everything. Editors sign in on the dashboard and can only
--   READ, plus ADD decisions, checks and links. Nobody on the dashboard can
--   edit or delete history. Visitors who are not signed in see nothing.
-- =====================================================================

-- ---------- editors (the allow-list) ---------------------------------
create table if not exists public.editors (
  email       text primary key check (email = lower(email)),
  name        text,
  newsroom    text,
  added_at    timestamptz not null default now()
);

-- True when the signed-in person's email is on the allow-list AND that
-- person has confirmed their email address (Supabase records this in
-- auth.users.email_confirmed_at; "Auto Confirm User" sets it at once).
-- "security definer" lets the check read the editors table even though
-- editors themselves cannot read it directly.
create or replace function public.is_editor()
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1
    from public.editors e
    join auth.users u on u.id = auth.uid()
    where e.email = lower(coalesce(auth.jwt() ->> 'email', ''))
      and lower(u.email) = e.email
      and u.email_confirmed_at is not null
  );
$$;

-- ---------- sources --------------------------------------------------
create table if not exists public.sources (
  id              text primary key,                 -- e.g. 'kenya_law_judgments'
  name            text not null,                    -- shown on the dashboard
  short_name      text not null,                    -- the tag on lead cards
  kind            text not null,                    -- fetcher type
  url             text not null,
  enabled         boolean not null default true,
  last_checked_at timestamptz,
  last_status     text not null default 'never'
                  check (last_status in ('ok','stale','down','never')),
  last_new_count  integer not null default 0,
  last_new_at     timestamptz,
  last_error      text
);

-- ---------- documents ------------------------------------------------
create table if not exists public.documents (
  id                bigint generated always as identity primary key,
  source_id         text not null references public.sources(id),
  url               text not null unique,           -- the page we found
  file_url          text,                           -- the PDF, if any
  title             text,
  published_on      date,
  fetched_at        timestamptz not null default now(),
  sha256            text,                           -- fingerprint of what we fetched
  content_type      text,
  bytes             integer,
  extraction        text,                           -- 'html', 'pdf-text', 'none'
  text              text,                           -- extracted text (capped)
  status            text not null default 'new'
                    check (status in ('new','analysed','skipped','error')),
  error             text,
  manual            boolean not null default false  -- came from "Add by link"
);
-- added after review: retries for failed documents (safe to re-run)
alter table public.documents add column if not exists attempts integer not null default 1;
create index if not exists documents_source_idx on public.documents(source_id, published_on desc);

-- ---------- leads ----------------------------------------------------
create table if not exists public.leads (
  id               bigint generated always as identity primary key,
  document_id      bigint not null references public.documents(id) on delete cascade,
  part_label       text,                            -- e.g. 'Gazette Notice No. 1234'
  created_at       timestamptz not null default now(),
  headline         text not null,
  summary          text not null,
  quote            text,
  quote_verified   boolean not null default false,  -- ladder level 2 (quote)
  figures_checked  jsonb not null default '[]',     -- [{"figure":"214","found":true},..]
  figures_ok       boolean not null default false,  -- ladder level 2 (figures)
  category         text,
  severity         text not null check (severity in ('High','Medium','Low')),
  severity_rule    text,                            -- which rubric rule the model used
  angle_title      text,
  angle_body       text,
  more_angles      jsonb not null default '[]',
  follow_ups       jsonb not null default '[]',
  legal_flags      text,
  human_checks     jsonb not null default '{}',     -- {"3":[...],"4":[...],"5":[...]}
  model            text,
  prompt_version   text,
  rules_sha256     text,                            -- which version of house rules
  raw              jsonb,                           -- full model answer, for audits
  unique (document_id, part_label)
);
create index if not exists leads_created_idx on public.leads(created_at desc);

-- ---------- decisions (append-only) ----------------------------------
create table if not exists public.decisions (
  id            bigint generated always as identity primary key,
  lead_id       bigint not null references public.leads(id) on delete cascade,
  status        text not null check (status in ('new','docket','hold','dismissed','assigned')),
  note          text,
  editor_id     uuid default auth.uid(),
  editor_email  text default lower(auth.jwt() ->> 'email'),
  created_at    timestamptz not null default now()
);
create index if not exists decisions_lead_idx on public.decisions(lead_id, created_at desc);

-- ---------- checks (append-only ladder ticks) ------------------------
create table if not exists public.checks (
  id            bigint generated always as identity primary key,
  lead_id       bigint not null references public.leads(id) on delete cascade,
  level         smallint not null check (level between 2 and 5),   -- 2 = editor resolved an auto-check flag
  item_index    smallint not null check (item_index >= 0),
  checked       boolean not null,
  editor_id     uuid default auth.uid(),
  editor_email  text default lower(auth.jwt() ->> 'email'),
  created_at    timestamptz not null default now()
);
create index if not exists checks_lead_idx on public.checks(lead_id, created_at desc);

-- ---------- manual submissions --------------------------------------
create table if not exists public.manual_submissions (
  id            bigint generated always as identity primary key,
  url           text not null check (url ~* '^https?://'),
  editor_id     uuid default auth.uid(),
  editor_email  text default lower(auth.jwt() ->> 'email'),
  created_at    timestamptz not null default now(),
  processed_at  timestamptz,
  document_id   bigint references public.documents(id),
  error         text
);
-- How many runs could not reach the link's site (gives up after 3).
alter table public.manual_submissions add column if not exists attempts integer not null default 0;

-- ---------- runs ------------------------------------------------------
create table if not exists public.runs (
  id            bigint generated always as identity primary key,
  started_at    timestamptz not null default now(),
  finished_at   timestamptz,
  status        text not null default 'running' check (status in ('running','ok','partial','failed')),
  docs_new      integer not null default 0,
  leads_new     integer not null default 0,
  model         text,
  notes         jsonb not null default '[]'
);

-- ---------- the view the dashboard reads -----------------------------
-- security_invoker = true means the view obeys the reader's own
-- permissions (RLS) instead of the view owner's. Without it, a view
-- could leak rows to people who should not see them.
create or replace view public.lead_feed
with (security_invoker = true) as
-- The lead columns are listed one by one (not l.*), so adding a column to
-- leads later does not stop this file from running again. New columns go
-- at the END of this list: Postgres can add view columns, not reorder them.
select
  l.id, l.document_id, l.part_label, l.created_at, l.headline, l.summary,
  l.quote, l.quote_verified, l.figures_checked, l.figures_ok, l.category,
  l.severity, l.severity_rule, l.angle_title, l.angle_body, l.more_angles,
  l.follow_ups, l.legal_flags, l.human_checks, l.model, l.prompt_version,
  l.rules_sha256, l.raw,
  d.url            as doc_url,
  d.file_url       as doc_file_url,
  d.title          as doc_title,
  d.published_on   as doc_published_on,
  d.fetched_at     as doc_fetched_at,
  d.sha256         as doc_sha256,
  d.bytes          as doc_bytes,
  d.extraction     as doc_extraction,
  d.manual         as doc_manual,
  s.id             as source_id,
  s.short_name     as source_short_name,
  s.name           as source_name,
  coalesce(ld.status, 'new') as status,
  ld.editor_email  as status_by,
  ld.created_at    as status_at
from public.leads l
join public.documents d on d.id = l.document_id
join public.sources  s on s.id = d.source_id
left join lateral (
  select x.status, x.editor_email, x.created_at
  from public.decisions x
  where x.lead_id = l.id
  order by x.created_at desc, x.id desc
  limit 1
) ld on true;

-- Latest state of every ladder tick (one row per lead, level and item).
-- The dashboard reads this instead of the full history, so it stays small.
create or replace view public.latest_checks
with (security_invoker = true) as
select distinct on (lead_id, level, item_index)
  lead_id, level, item_index, checked, editor_email, created_at
from public.checks
order by lead_id, level, item_index, created_at desc, id desc;

-- ---------- row level security --------------------------------------
alter table public.editors            enable row level security;
alter table public.sources            enable row level security;
alter table public.documents          enable row level security;
alter table public.leads              enable row level security;
alter table public.decisions          enable row level security;
alter table public.checks             enable row level security;
alter table public.manual_submissions enable row level security;
alter table public.runs               enable row level security;

-- Start from "nobody can do anything" for the two dashboard roles,
-- then grant exactly what is needed.
revoke all on public.editors, public.sources, public.documents, public.leads,
  public.decisions, public.checks, public.manual_submissions, public.runs,
  public.lead_feed, public.latest_checks
  from anon, authenticated;

grant select on public.sources, public.documents, public.leads, public.decisions,
  public.checks, public.manual_submissions, public.runs, public.lead_feed,
  public.latest_checks
  to authenticated;
grant insert (lead_id, status, note) on public.decisions to authenticated;
grant insert (lead_id, level, item_index, checked) on public.checks to authenticated;
grant insert (url) on public.manual_submissions to authenticated;
grant execute on function public.is_editor() to authenticated;

-- Policies: signed in AND on the editors list.
do $$
declare t text;
begin
  foreach t in array array['sources','documents','leads','decisions','checks','manual_submissions','runs'] loop
    execute format('drop policy if exists "editors can read" on public.%I', t);
    execute format('create policy "editors can read" on public.%I for select to authenticated using ((select public.is_editor()))', t);
  end loop;
end $$;

drop policy if exists "editors can add decisions" on public.decisions;
create policy "editors can add decisions" on public.decisions
  for insert to authenticated
  with check ((select public.is_editor()) and editor_id = (select auth.uid()));

drop policy if exists "editors can add checks" on public.checks;
create policy "editors can add checks" on public.checks
  for insert to authenticated
  with check ((select public.is_editor()) and editor_id = (select auth.uid()));

drop policy if exists "editors can add links" on public.manual_submissions;
create policy "editors can add links" on public.manual_submissions
  for insert to authenticated
  with check ((select public.is_editor()) and editor_id = (select auth.uid()));

-- ---------- Assign is refused unless the ladder is complete -----------
-- The dashboard locks the Assign button, but a button can be bypassed.
-- This check runs inside the database before any decision is saved, so
-- an 'assigned' decision is refused unless all five levels are clear.
-- It follows exactly the same rules as ladderState() in app.js:
--   level 1  the document has a fingerprint (sha256)
--   level 2  the quote was found in the document, and either every figure
--            was found or an editor resolved the figure flag (latest
--            level-2 tick is true). A quote that was not found cannot be
--            resolved by an editor.
--   3, 4, 5  the latest tick of every item is true. The items are the
--            lead's human_checks list for that level (one item if empty).
create or replace function public.ladder_missing(p_lead bigint)
returns text[]
language plpgsql
stable
security definer
set search_path = public, pg_temp
as $$
declare
  v_sha text; v_qv boolean; v_fok boolean; v_hc jsonb;
  v_n int; v_ok boolean; lv int;
  missing text[] := '{}';
begin
  select d.sha256, l.quote_verified, l.figures_ok, l.human_checks
    into v_sha, v_qv, v_fok, v_hc
  from public.leads l join public.documents d on d.id = l.document_id
  where l.id = p_lead;
  if not found then
    return array['the lead does not exist'];
  end if;
  if coalesce(v_sha, '') = '' then
    missing := missing || 'level 1 (the document has no fingerprint)'::text;
  end if;
  if not coalesce(v_qv, false) then
    missing := missing || 'level 2 (the quote was not found in the document)'::text;
  elsif not coalesce(v_fok, false) and not coalesce((
      select c.checked from public.checks c
      where c.lead_id = p_lead and c.level = 2 and c.item_index = 0
      order by c.created_at desc, c.id desc limit 1), false) then
    missing := missing || 'level 2 (a figure was not found and nobody has resolved it)'::text;
  end if;
  for lv in 3..5 loop
    v_n := case
      when jsonb_typeof(v_hc) = 'object' and jsonb_typeof(v_hc -> lv::text) = 'array'
        then greatest(jsonb_array_length(v_hc -> lv::text), 1)
      else 1 end;
    select bool_and(coalesce(t.checked, false)) into v_ok
    from generate_series(0, v_n - 1) as i(idx)
    left join lateral (
      select c.checked from public.checks c
      where c.lead_id = p_lead and c.level = lv and c.item_index = i.idx
      order by c.created_at desc, c.id desc limit 1
    ) t on true;
    if not v_ok then
      missing := missing || ('level ' || lv || ' (not every box is ticked)');
    end if;
  end loop;
  return missing;
end $$;
revoke all on function public.ladder_missing(bigint) from public, anon, authenticated;

create or replace function public.guard_assign()
returns trigger
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare missing text[];
begin
  if new.status = 'assigned' then
    missing := public.ladder_missing(new.lead_id);
    if cardinality(missing) > 0 then
      raise exception using
        errcode = 'check_violation',
        message = 'Assign refused: this lead has not cleared the fact-check ladder. Still open: '
                  || array_to_string(missing, '; ') || '.',
        hint = 'Finish the open levels on the card, then press Assign again.';
    end if;
  end if;
  return new;
end $$;
revoke all on function public.guard_assign() from public, anon, authenticated;

drop trigger if exists decisions_guard_assign on public.decisions;
create trigger decisions_guard_assign
  before insert on public.decisions
  for each row execute function public.guard_assign();

-- An assigned lead keeps a complete ladder: unticking a box on it is
-- refused. To reopen a check, move the lead to Hold first, then untick.
create or replace function public.guard_untick()
returns trigger
language plpgsql
security definer
set search_path = public, pg_temp
as $$
begin
  if not new.checked and (
      select d.status from public.decisions d where d.lead_id = new.lead_id
      order by d.created_at desc, d.id desc limit 1) = 'assigned' then
    raise exception using
      errcode = 'check_violation',
      message = 'Untick refused: this lead is already assigned. Move it to Hold first, then untick the box.',
      hint = 'This keeps every assigned lead backed by a complete fact-check ladder.';
  end if;
  return new;
end $$;
revoke all on function public.guard_untick() from public, anon, authenticated;

drop trigger if exists checks_guard_untick on public.checks;
create trigger checks_guard_untick
  before insert on public.checks
  for each row execute function public.guard_untick();

-- Decisions, checks and links have no update or delete policies, so the
-- history cannot be rewritten from the dashboard. The pipeline (database password) is not affected.

-- =====================================================================
-- NOTIFICATIONS (added 2 Dec 2026). Safe to run again on the 19 Nov schema.
-- =====================================================================

-- Set when a lead went out in a digest, so each lead is sent only once.
alter table public.leads add column if not exists notified_at timestamptz;

-- Each editor's own choices. No row = the defaults below.
create table if not exists public.notification_prefs (
  editor_email  text primary key default lower(auth.jwt() ->> 'email')
                check (editor_email = lower(editor_email)),
  email_digest  boolean not null default true,
  push          boolean not null default true,
  min_severity  text not null default 'Low' check (min_severity in ('High','Medium','Low')),
  source_alerts boolean not null default false,
  updated_at    timestamptz not null default now()
);

create or replace function public.touch_updated_at()
returns trigger language plpgsql set search_path = public, pg_temp as $$
begin
  new.updated_at := now();
  return new;
end $$;
revoke all on function public.touch_updated_at() from public, anon, authenticated;
drop trigger if exists notification_prefs_touch on public.notification_prefs;
create trigger notification_prefs_touch
  before update on public.notification_prefs
  for each row execute function public.touch_updated_at();

-- One row per browser or phone that said yes to notifications.
create table if not exists public.push_subscriptions (
  id            bigint generated always as identity primary key,
  editor_email  text not null default lower(auth.jwt() ->> 'email'),
  endpoint      text not null unique check (endpoint ~* '^https://'),
  p256dh        text not null,
  auth          text not null,
  user_agent    text,
  created_at    timestamptz default now(),
  last_ok_at    timestamptz,
  failures      integer not null default 0
);
create index if not exists push_subscriptions_editor_idx on public.push_subscriptions(editor_email);

-- At most 10 devices per editor (added 3 Dec 2026).
create or replace function public.push_subscriptions_limit()
returns trigger
language plpgsql
security definer
set search_path = public, pg_temp
as $$
begin
  if (select count(*) from public.push_subscriptions where editor_email = new.editor_email) >= 10 then
    raise exception using
      errcode = 'check_violation',
      message = 'You already have notifications switched on for 10 devices. Turn them off on a device '
                || 'you no longer use, then try again.';
  end if;
  return new;
end $$;
revoke all on function public.push_subscriptions_limit() from public, anon, authenticated;
drop trigger if exists push_subscriptions_limit on public.push_subscriptions;
create trigger push_subscriptions_limit
  before insert on public.push_subscriptions
  for each row execute function public.push_subscriptions_limit();

-- Which lead reached whom, on which channel (added 3 Dec 2026). Lets each
-- person get every lead exactly once even when a send to someone else
-- fails. recipient: the editor's email (email, push) or the chat id
-- (telegram). Only the pipeline reads and writes it.
create table if not exists public.lead_deliveries (
  lead_id      bigint not null references public.leads(id) on delete cascade,
  channel      text not null check (channel in ('email','push','telegram')),
  recipient    text not null,
  delivered_at timestamptz not null default now(),
  primary key (lead_id, channel, recipient)
);

-- What was sent. Recipients are stored masked (g***@nmg.co.ke).
create table if not exists public.notifications_log (
  id          bigint generated always as identity primary key,
  run_id      bigint references public.runs(id) on delete set null,
  channel     text not null check (channel in ('email','push','telegram')),
  recipient   text,
  lead_count  integer not null default 0,
  status      text not null check (status in ('sent','failed','skipped')),
  error       text,
  created_at  timestamptz default now()
);
create index if not exists notifications_log_created_idx on public.notifications_log(created_at desc);

-- Small facts about this database. The setup check reads schema_version.
create table if not exists public.app_meta (
  key   text primary key,
  value text
);

-- ---------- who can do what (notifications) ---------------------------
alter table public.notification_prefs enable row level security;
alter table public.push_subscriptions enable row level security;
alter table public.notifications_log  enable row level security;
alter table public.app_meta           enable row level security;
alter table public.lead_deliveries    enable row level security;
revoke all on public.lead_deliveries from anon, authenticated;

revoke all on public.notification_prefs, public.push_subscriptions,
  public.notifications_log, public.app_meta from anon, authenticated;

-- Prefs: read, add and change only your own row (upsert on editor_email).
grant select on public.notification_prefs to authenticated;
grant insert (editor_email, email_digest, push, min_severity, source_alerts)
  on public.notification_prefs to authenticated;
grant update (editor_email, email_digest, push, min_severity, source_alerts)
  on public.notification_prefs to authenticated;
-- Devices: read, add and remove only your own. No editing.
grant select, delete on public.push_subscriptions to authenticated;
grant insert (editor_email, endpoint, p256dh, auth, user_agent)
  on public.push_subscriptions to authenticated;
grant select on public.notifications_log, public.app_meta to authenticated;

drop policy if exists "editors read own prefs" on public.notification_prefs;
create policy "editors read own prefs" on public.notification_prefs
  for select to authenticated
  using ((select public.is_editor()) and editor_email = lower((select auth.jwt()) ->> 'email'));
drop policy if exists "editors add own prefs" on public.notification_prefs;
create policy "editors add own prefs" on public.notification_prefs
  for insert to authenticated
  with check ((select public.is_editor()) and editor_email = lower((select auth.jwt()) ->> 'email'));
drop policy if exists "editors change own prefs" on public.notification_prefs;
create policy "editors change own prefs" on public.notification_prefs
  for update to authenticated
  using ((select public.is_editor()) and editor_email = lower((select auth.jwt()) ->> 'email'))
  with check ((select public.is_editor()) and editor_email = lower((select auth.jwt()) ->> 'email'));

drop policy if exists "editors read own devices" on public.push_subscriptions;
create policy "editors read own devices" on public.push_subscriptions
  for select to authenticated
  using ((select public.is_editor()) and editor_email = lower((select auth.jwt()) ->> 'email'));
drop policy if exists "editors add own devices" on public.push_subscriptions;
create policy "editors add own devices" on public.push_subscriptions
  for insert to authenticated
  with check ((select public.is_editor()) and editor_email = lower((select auth.jwt()) ->> 'email'));
drop policy if exists "editors remove own devices" on public.push_subscriptions;
create policy "editors remove own devices" on public.push_subscriptions
  for delete to authenticated
  using ((select public.is_editor()) and editor_email = lower((select auth.jwt()) ->> 'email'));

drop policy if exists "editors can read" on public.notifications_log;
create policy "editors can read" on public.notifications_log
  for select to authenticated using ((select public.is_editor()));
drop policy if exists "editors can read" on public.app_meta;
create policy "editors can read" on public.app_meta
  for select to authenticated using ((select public.is_editor()));

-- =====================================================================
-- ADMIN SETTINGS (added 4 Dec 2026). Safe to run again on any earlier
-- version. An admin can change the AI, email, phone alerts, Telegram and
-- testers from the dashboard's Settings page. Every rule is checked here,
-- in the database, not only in the browser.
-- =====================================================================

-- ---------- admins ----------------------------------------------------
alter table public.editors add column if not exists is_admin boolean not null default false;

-- True when the signed-in person is an editor AND an admin.
create or replace function public.is_admin()
returns boolean
language sql
stable
security definer
set search_path = public, pg_temp
as $$
  select public.is_editor() and exists (
    select 1 from public.editors e
    where e.email = lower(coalesce(auth.jwt() ->> 'email', '')) and e.is_admin);
$$;

-- For an existing install: make someone the first admin. Only the database
-- owner can run it (Supabase > SQL Editor):  select public.make_first_admin('grace@nmg.co.ke');
create or replace function public.make_first_admin(p_email text)
returns void
language plpgsql
set search_path = public, pg_temp
as $$
declare v text := lower(btrim(coalesce(p_email, '')));
begin
  if v !~ '^[^@\s]+@[^@\s]+\.[^@\s]+$' then
    raise exception 'That does not look like an email address: %', p_email;
  end if;
  insert into public.editors (email, is_admin) values (v, true)
    on conflict (email) do update set is_admin = true;
end $$;
revoke all on function public.make_first_admin(text) from public, anon, authenticated;

-- ---------- private schema: never reachable from the dashboard ------------
-- Supabase's Data API only serves the schemas it exposes (public). The
-- dashboard roles also get no rights here at all.
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

create table if not exists private.secrets (
  name        text primary key,
  value       text not null,
  hint        text,
  updated_by  text,
  updated_at  timestamptz not null default now()
);
-- Logins of removed editors, deleted by the next run (Supabase Admin API).
create table if not exists private.login_deletions (
  email         text primary key,
  requested_by  text,
  requested_at  timestamptz not null default now(),
  error         text
);
revoke all on all tables in schema private from public, anon, authenticated;

create or replace function private.mask_email(p text)
returns text language sql immutable set search_path = pg_temp as $$
  select case when p is null then null
              when position('@' in p) = 0 then '***'
              else left(p, 1) || '***@' || split_part(p, '@', 2) end;
$$;
revoke all on function private.mask_email(text) from public, anon, authenticated;

create or replace function private.require_admin()
returns text language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  if not coalesce(public.is_admin(), false) then
    raise exception using errcode = '42501', message = 'Only an admin can do this.',
      hint = 'Ask an admin on your newsroom''s Lead Desk.';
  end if;
  return lower(auth.jwt() ->> 'email');
end $$;
revoke all on function private.require_admin() from public, anon, authenticated;

-- ---------- the AI services (one row per provider) ------------------------
-- The pipeline rewrites this list from pipeline/databaiz/providers.py on
-- every run. This seed lets a fresh install show it before the first run.
create table if not exists public.ai_providers (
  id        text primary key,
  label     text not null,
  key_name  text not null,
  key_url   text,
  models    jsonb not null default '[]',   -- recommended models, first = default
  free      boolean not null default false,
  notes     text,
  position  integer not null default 0
);
insert into public.ai_providers (id, label, key_name, key_url, models, free, notes, position) values
  ('gemini', 'Google Gemini', 'GEMINI_API_KEY', 'https://aistudio.google.com/apikey', '["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.5-flash", "gemini-3.6-flash"]'::jsonb, true, 'Free key, no card. Google may let staff read what you send on the free plan, so it suits public documents only. Daily limits are shown in Google AI Studio.', 1),
  ('anthropic', 'Anthropic Claude', 'ANTHROPIC_API_KEY', 'https://platform.claude.com/settings/keys', '["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]'::jsonb, false, 'Paid: minimum top-up USD 5. Haiku 5.5 costs about USD 3 to 5 a month at full use. Set a monthly spend limit in the Claude Console.', 2),
  ('openai', 'OpenAI', 'OPENAI_API_KEY', 'https://platform.openai.com/api-keys', '["gpt-6-luna", "gpt-5-nano"]'::jsonb, false, 'Paid: minimum top-up USD 5. Switch off auto-reload in billing settings.', 3),
  ('openrouter', 'OpenRouter', 'OPENROUTER_API_KEY', 'https://openrouter.ai/settings/keys', '["openai/gpt-5-nano"]'::jsonb, false, 'One key for many companies'' models. Type any model id from openrouter.ai/models. Ids ending :free cost nothing but allow about 50 requests a day.', 4),
  ('groq', 'Groq', 'GROQ_API_KEY', 'https://console.groq.com/keys', '["openai/gpt-oss-120b", "openai/gpt-oss-20b"]'::jsonb, true, 'Free tier is small (about 8,000 tokens a minute), so long documents are sent in several parts with shorter instructions. Best as a back-up.', 5),
  ('custom', 'Other (OpenAI-compatible)', 'CUSTOM_AI_KEY', '', '[]'::jsonb, false, 'Any service that speaks the OpenAI chat format: type its address (base URL), the key and the model id in Settings.', 6)
on conflict (id) do update set label = excluded.label, key_name = excluded.key_name,
  key_url = excluded.key_url, models = excluded.models, free = excluded.free,
  notes = excluded.notes, position = excluded.position;

-- ---------- plain settings (readable by editors, written by admins) -------
create table if not exists public.app_settings (
  key         text primary key,
  value       jsonb,
  updated_by  text,
  updated_at  timestamptz not null default now()
);

-- What the pipeline and the Setup check found when they last used each
-- service ('ai:gemini', 'email', ...). Admins read it.
create table if not exists public.connection_status (
  name        text primary key,
  ok          boolean not null,
  message     text,
  checked_at  timestamptz not null default now()
);

-- Testers added in Settings. The next run (or the "Send tester invites"
-- workflow) creates their login and emails them a temporary password.
create table if not exists public.editor_invites (
  id            bigint generated always as identity primary key,
  email         text not null check (email = lower(email)),
  name          text,
  invited_by    text default lower(auth.jwt() ->> 'email'),
  created_at    timestamptz not null default now(),
  processed_at  timestamptz,
  outcome       text check (outcome in ('sent', 'existing')),
  error         text
);
create index if not exists editor_invites_email_idx on public.editor_invites(email, id desc);

-- ---------- keys: write-only from the browser -----------------------------
create or replace function private.secret_names()
returns text[] language sql immutable set search_path = pg_temp as $$
  select array['GEMINI_API_KEY','ANTHROPIC_API_KEY','OPENAI_API_KEY','OPENROUTER_API_KEY','GROQ_API_KEY',
               'CUSTOM_AI_KEY','SMTP_PASSWORD','TELEGRAM_BOT_TOKEN','VAPID_PRIVATE_KEY','SUPABASE_SECRET_KEY'];
$$;
revoke all on function private.secret_names() from public, anon, authenticated;

create or replace function public.set_secret(p_name text, p_value text)
returns void
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  who text := private.require_admin();
  v text := btrim(coalesce(p_value, ''), E' \t\r\n\u00a0\u200b\u200c\u200d\u2060\ufeff');
  prov text;
  ord jsonb;
  n int;
begin
  if p_name is null or not (p_name = any(private.secret_names())) then
    raise exception using errcode = '22023', message = 'Lead Desk does not use a key called ' || coalesce(p_name, '(empty)') || '.';
  end if;
  -- Google shows app passwords as four groups of four letters: remove those
  -- spaces only. Any other password is kept exactly as typed.
  if p_name = 'SMTP_PASSWORD' and regexp_replace(v, E'[\\s\u00a0]', '', 'g') ~ '^[A-Za-z]{16}$' then
    v := regexp_replace(v, E'[\\s\u00a0]', '', 'g');
  end if;
  if v = '' then
    raise exception using errcode = '22023', message = 'Paste a value first.';
  end if;
  if length(v) > 4000 then
    raise exception using errcode = '22023', message = 'That is too long to be a key. Copy only the key.';
  end if;
  if v ~ E'[\u00a0\u200b\u200c\u200d\u2060\ufeff\u00ad]' then
    raise exception using errcode = '22023',
      message = 'This key contains an invisible character. Copy it again and paste it once.';
  end if;
  if p_name <> 'SMTP_PASSWORD' and v ~ '\s' then
    raise exception using errcode = '22023', message = 'A key has no spaces or line breaks in it. Copy only the key.';
  end if;
  n := length(v);
  if n >= 16 and n % 2 = 0 and left(v, n / 2) = right(v, n / 2) then
    raise exception using errcode = '22023', message = 'This looks like the key pasted twice. Paste it once.';
  end if;
  if p_name = 'SUPABASE_SECRET_KEY' and v like 'sb_publishable_%' then
    raise exception using errcode = '22023',
      message = 'This is the publishable key. Paste the SECRET key (it starts with sb_secret_).';
  end if;
  if p_name = 'VAPID_PRIVATE_KEY' and v !~ '^[A-Za-z0-9_-]{43}=?$' then
    raise exception using errcode = '22023',
      message = 'This is not a private notification key (it should be 43 letters and numbers).';
  end if;
  if p_name = 'TELEGRAM_BOT_TOKEN' and v !~ '^\d+:[A-Za-z0-9_-]{30,}$' then
    raise exception using errcode = '22023',
      message = 'This is not a bot token. It looks like 123456789:ABC... (from @BotFather).';
  end if;
  insert into private.secrets (name, value, hint, updated_by, updated_at)
    values (p_name, v, case when p_name in ('SMTP_PASSWORD', 'VAPID_PRIVATE_KEY') or n < 16 then 'set'
                         else '…' || right(v, 4) end, who, now())
    on conflict (name) do update set value = excluded.value, hint = excluded.hint,
      updated_by = excluded.updated_by, updated_at = excluded.updated_at;
  -- A key for an AI service that is not in the order yet joins at the end,
  -- so one paste is enough.
  select a.id into prov from public.ai_providers a where a.key_name = p_name;
  if prov is not null then
    select s.value into ord from public.app_settings s where s.key = 'ai.provider_order';
    if ord is not null and jsonb_typeof(ord) = 'array' and not (ord ? prov) then
      update public.app_settings set value = ord || to_jsonb(prov), updated_by = who, updated_at = now()
        where key = 'ai.provider_order';
    end if;
  end if;
end $$;

create or replace function public.clear_secret(p_name text)
returns void
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare who text := private.require_admin();
begin
  if p_name is null or not (p_name = any(private.secret_names())) then
    raise exception using errcode = '22023', message = 'Lead Desk does not use a key called ' || coalesce(p_name, '(empty)') || '.';
  end if;
  delete from private.secrets where name = p_name;
end $$;

-- Which keys are saved: name, last 4 characters, who saved it and when.
-- Never the value.
create or replace function public.secret_status()
returns table (name text, hint text, updated_by text, updated_at timestamptz)
language plpgsql
stable
security definer
set search_path = public, pg_temp
as $$
begin
  perform private.require_admin();
  return query select s.name, s.hint, private.mask_email(s.updated_by), s.updated_at
    from private.secrets s order by s.name;
end $$;

-- ---------- settings: allow-list and checks per key -----------------------
create or replace function public.set_setting(p_key text, p_value jsonb)
returns void
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  who text := private.require_admin();
  t text := case when p_value is null then 'null' else jsonb_typeof(p_value) end;
  s text := case when t = 'string' then btrim(p_value #>> '{}') else null end;
  num numeric;
  bad text;
  email_re text := '^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$';
  old jsonb := (select a.value from public.app_settings a where a.key = p_key);
  -- A key or password is only ever sent to the address it was saved with:
  -- when the address changes, the matching secret is forgotten and must be
  -- pasted again.
  tied text := case when p_key in ('email.smtp_host', 'email.smtp_port', 'email.smtp_user') then 'SMTP_PASSWORD'
                    when p_key = 'ai.custom_base_url' then 'CUSTOM_AI_KEY' end;
begin
  -- An empty value removes the setting (GitHub's value, if any, is used again).
  if t = 'null' or s = '' or (t = 'array' and jsonb_array_length(p_value) = 0)
     or (t = 'object' and p_value = '{}'::jsonb) then
    if p_key not in ('ai.provider_order','ai.models','ai.custom_base_url','ai.max_calls_per_run',
                     'email.smtp_host','email.smtp_port','email.smtp_user','email.smtp_from',
                     'email.alert_email','push.vapid_public_key','telegram.chat_id','contact_email') then
      raise exception using errcode = '22023', message = 'Lead Desk has no setting called ' || coalesce(p_key, '(empty)') || '.';
    end if;
    delete from public.app_settings where key = p_key;
    if tied is not null and old is not null then
      delete from private.secrets where name = tied;
    end if;
    return;
  end if;
  if t = 'string' then
    p_value := to_jsonb(s);
  end if;
  case p_key
  when 'ai.provider_order' then
    if t <> 'array' then raise exception using errcode = '22023', message = 'The AI order must be a list.'; end if;
    select x into bad from jsonb_array_elements(p_value) e(x)
      where jsonb_typeof(x) <> 'string' or not exists (select 1 from public.ai_providers a where a.id = x #>> '{}') limit 1;
    if bad is not null then
      raise exception using errcode = '22023', message = 'Unknown AI service in the order: ' || bad || '.';
    end if;
    if (select count(distinct x) from jsonb_array_elements(p_value) e(x)) <> jsonb_array_length(p_value) then
      raise exception using errcode = '22023', message = 'Each AI service can be in the order once.';
    end if;
  when 'ai.models' then
    if t <> 'object' then raise exception using errcode = '22023', message = 'Models must be a list of service: model.'; end if;
    select k into bad from jsonb_each(p_value) e(k, m)
      where not exists (select 1 from public.ai_providers a where a.id = k)
         or jsonb_typeof(m) <> 'string' or (m #>> '{}') !~ '^[A-Za-z0-9._:/@+-]{1,200}$' limit 1;
    if bad is not null then
      raise exception using errcode = '22023',
        message = 'The model for ' || bad || ' is not a model id (letters, numbers, - . _ : / only).';
    end if;
  when 'ai.custom_base_url' then
    if s is null or s !~ '^https://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(:[0-9]{1,5})?(/[A-Za-z0-9._~%/-]*)?$' or length(s) > 300 then
      raise exception using errcode = '22023',
        message = 'The address must start with https:// and be a plain web address (no spaces, no @, no ? or #).';
    end if;
  when 'ai.max_calls_per_run' then
    begin
      num := (p_value #>> '{}')::numeric;
    exception when others then
      num := null;
    end;
    if num is null or num <> trunc(num) or num < 1 or num > 100 then
      raise exception using errcode = '22023', message = 'AI calls per run must be a whole number from 1 to 100.';
    end if;
    p_value := to_jsonb(num::int);
  when 'email.smtp_port' then
    begin
      num := (p_value #>> '{}')::numeric;
    exception when others then
      num := null;
    end;
    if num is null or num <> trunc(num) or num < 1 or num > 65535 then
      raise exception using errcode = '22023', message = 'The port is a number, usually 587 (or 465).';
    end if;
    p_value := to_jsonb(num::int);
  when 'email.smtp_host' then
    if s is null or s !~ '^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$' then
      raise exception using errcode = '22023', message = 'The mail server is a name like smtp.gmail.com.';
    end if;
  when 'email.smtp_user' then
    if s is null or s ~ '\s' or length(s) > 254 then
      raise exception using errcode = '22023', message = 'The user name has no spaces (for Gmail: your full address).';
    end if;
  when 'email.smtp_from', 'contact_email' then
    if s is null or s !~ email_re then
      raise exception using errcode = '22023', message = 'That does not look like an email address.';
    end if;
  when 'email.alert_email' then
    if s is null or exists (select 1 from regexp_split_to_table(s, '[,;\s]+') a where a <> '' and a !~ email_re) then
      raise exception using errcode = '22023', message = 'Type one email address, or several separated by commas.';
    end if;
    if length(s) > 1000 or (select count(*) from regexp_split_to_table(s, '[,;\s]+') a where a <> '') > 10 then
      raise exception using errcode = '22023', message = 'At most 10 addresses can get the alerts.';
    end if;
  when 'push.vapid_public_key' then
    if s is null or s !~ '^B[A-Za-z0-9_-]{86}$' then
      raise exception using errcode = '22023', message = 'This is not a public notification key (87 characters starting with B).';
    end if;
  when 'telegram.chat_id' then
    if s is null or s !~ '^(-?\d{1,20}|@[A-Za-z0-9_]{5,})$' then
      raise exception using errcode = '22023', message = 'The chat id is a number such as -123456789 (minus sign included).';
    end if;
  else
    raise exception using errcode = '22023', message = 'Lead Desk has no setting called ' || coalesce(p_key, '(empty)') || '.';
  end case;
  insert into public.app_settings (key, value, updated_by, updated_at) values (p_key, p_value, who, now())
    on conflict (key) do update set value = excluded.value, updated_by = excluded.updated_by,
      updated_at = excluded.updated_at;
  if tied is not null and old is distinct from p_value then
    delete from private.secrets where name = tied;
  end if;
end $$;

-- ---------- testers and editors -------------------------------------------
create or replace function public.add_editor(p_email text, p_name text, p_admin boolean default false)
returns void
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  who text := private.require_admin();
  v text := lower(btrim(coalesce(p_email, '')));
  nm text := nullif(btrim(coalesce(p_name, '')), '');
begin
  if v !~ '^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$' or length(v) > 254 then
    raise exception using errcode = '22023', message = 'That does not look like an email address.';
  end if;
  if length(coalesce(nm, '')) > 100 then
    raise exception using errcode = '22023', message = 'The name is too long (100 characters at most).';
  end if;
  insert into public.editors (email, name, newsroom, is_admin)
    values (v, nm, (select e.newsroom from public.editors e where e.email = who), coalesce(p_admin, false))
    on conflict (email) do update set name = coalesce(excluded.name, public.editors.name),
      is_admin = public.editors.is_admin or excluded.is_admin;
  delete from private.login_deletions where email = v;
  if not exists (select 1 from public.editor_invites i where i.email = v and i.processed_at is null) then
    insert into public.editor_invites (email, name, invited_by) values (v, nm, who);
  end if;
end $$;

create or replace function public.remove_editor(p_email text)
returns void
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  who text := private.require_admin();
  v text := lower(btrim(coalesce(p_email, '')));
  target_admin boolean;
begin
  perform 1 from public.editors where is_admin for update;      -- one change at a time
  select e.is_admin into target_admin from public.editors e where e.email = v;
  if not found then
    raise exception using errcode = '22023', message = 'That person is not on the editors list.';
  end if;
  if target_admin and not exists (
      select 1 from public.editors e join auth.users u on lower(u.email) = e.email
      where e.is_admin and e.email <> v and u.email_confirmed_at is not null) then
    raise exception using errcode = '22023',
      message = 'This is the last admin who can sign in. Make someone else an admin first (they must have a login).';
  end if;
  delete from public.editors where email = v;                    -- access ends now (RLS)
  delete from public.notification_prefs where editor_email = v;
  delete from public.push_subscriptions where editor_email = v;
  delete from public.editor_invites where email = v and processed_at is null;
  insert into private.login_deletions (email, requested_by) values (v, who)
    on conflict (email) do update set requested_by = excluded.requested_by, requested_at = now(), error = null;
end $$;

create or replace function public.set_admin(p_email text, p_admin boolean)
returns void
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  who text := private.require_admin();
  v text := lower(btrim(coalesce(p_email, '')));
  cur boolean;
begin
  perform 1 from public.editors where is_admin for update;
  select e.is_admin into cur from public.editors e where e.email = v;
  if not found then
    raise exception using errcode = '22023', message = 'That person is not on the editors list.';
  end if;
  if cur and not coalesce(p_admin, false) and not exists (
      select 1 from public.editors e join auth.users u on lower(u.email) = e.email
      where e.is_admin and e.email <> v and u.email_confirmed_at is not null) then
    raise exception using errcode = '22023',
      message = 'This is the last admin who can sign in. Make someone else an admin first (they must have a login).';
  end if;
  update public.editors set is_admin = coalesce(p_admin, false) where email = v;
end $$;

create or replace function public.editor_list()
returns table (email text, name text, newsroom text, is_admin boolean, added_at timestamptz,
               invite_state text, invite_error text, last_sign_in_at timestamptz)
language plpgsql
stable
security definer
set search_path = public, pg_temp
as $$
begin
  perform private.require_admin();
  return query
  select e.email, e.name, e.newsroom, e.is_admin, e.added_at,
         case when i.id is null then 'none'
              when i.processed_at is null and i.error is null then 'pending'
              when i.processed_at is null then 'waiting'
              when i.outcome = 'existing' then 'existing'
              else 'sent' end,
         i.error,
         (select max(u.last_sign_in_at) from auth.users u where lower(u.email) = e.email)
  from public.editors e
  left join lateral (
    select x.id, x.processed_at, x.outcome, x.error from public.editor_invites x
    where x.email = e.email order by x.id desc limit 1) i on true
  order by e.is_admin desc, lower(coalesce(e.name, e.email)), e.email;
end $$;

-- ---------- who can do what (admin settings) ------------------------------
alter table public.app_settings      enable row level security;
alter table public.connection_status enable row level security;
alter table public.editor_invites    enable row level security;
alter table public.ai_providers      enable row level security;
revoke all on public.app_settings, public.connection_status, public.editor_invites, public.ai_providers
  from anon, authenticated;
grant select on public.app_settings, public.ai_providers, public.connection_status, public.editor_invites
  to authenticated;
grant insert (email, name) on public.editor_invites to authenticated;

drop policy if exists "editors can read" on public.app_settings;
create policy "editors can read" on public.app_settings
  for select to authenticated using ((select public.is_editor()));
drop policy if exists "editors can read" on public.ai_providers;
create policy "editors can read" on public.ai_providers
  for select to authenticated using ((select public.is_editor()));
drop policy if exists "admins can read" on public.connection_status;
create policy "admins can read" on public.connection_status
  for select to authenticated using ((select public.is_admin()));
drop policy if exists "admins can read" on public.editor_invites;
create policy "admins can read" on public.editor_invites
  for select to authenticated using ((select public.is_admin()));
drop policy if exists "admins can add" on public.editor_invites;
create policy "admins can add" on public.editor_invites
  for insert to authenticated with check ((select public.is_admin()));

-- The functions: signed-in people only; each one checks is_admin() inside.
do $$
declare f text;
begin
  foreach f in array array['public.is_admin()', 'public.set_secret(text, text)', 'public.clear_secret(text)',
                           'public.secret_status()', 'public.set_setting(text, jsonb)',
                           'public.add_editor(text, text, boolean)', 'public.remove_editor(text)',
                           'public.set_admin(text, boolean)', 'public.editor_list()'] loop
    execute format('revoke all on function %s from public, anon', f);
    execute format('grant execute on function %s to authenticated', f);
  end loop;
end $$;

insert into public.app_meta (key, value) values ('schema_version', '2026-12-04')
  on conflict (key) do update set value = excluded.value;
