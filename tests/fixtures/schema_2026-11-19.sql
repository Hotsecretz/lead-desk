-- =====================================================================
-- DatabAIz database schema (Supabase / PostgreSQL 15+)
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

-- No update or delete policies exist, so the history cannot be rewritten
-- from the dashboard. The pipeline (database password) is not affected.
