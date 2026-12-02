-- FOR LOCAL TESTS ONLY. Never run this on Supabase.
-- Recreates the small parts of Supabase that schema.sql relies on:
-- the anon/authenticated roles and the auth.uid() / auth.jwt() helpers,
-- using Supabase's own definitions (they read request.jwt.claims).
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon nologin; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated nologin; end if;
end $$;
create schema if not exists auth;
grant usage on schema auth to anon, authenticated;
grant usage on schema public to anon, authenticated;

create or replace function auth.jwt() returns jsonb language sql stable as $$
  select coalesce(
    nullif(current_setting('request.jwt.claim', true), ''),
    nullif(current_setting('request.jwt.claims', true), '')
  )::jsonb
$$;
create or replace function auth.uid() returns uuid language sql stable as $$
  select coalesce(
    nullif(current_setting('request.jwt.claim.sub', true), ''),
    (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')
  )::uuid
$$;
grant execute on function auth.jwt(), auth.uid() to anon, authenticated;

-- The columns of Supabase's auth.users that is_editor() reads. As in
-- Supabase, the dashboard roles cannot read this table themselves.
create table if not exists auth.users (
  id                 uuid primary key,
  email              text,
  email_confirmed_at timestamptz
);

-- Supabase grants table access to these roles by default; RLS then decides.
alter default privileges in schema public grant all on tables to anon, authenticated;
alter default privileges in schema public grant all on sequences to anon, authenticated;
-- Read by editor_list() (Settings > Testers and editors).
alter table auth.users add column if not exists last_sign_in_at timestamptz;
