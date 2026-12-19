-- GolfLeagueIQ Row Level Security (architecture section 19, "Supabase RLS: league data isolation").
--
-- GolfLeagueIQ's own server connects as the database owner and enforces every rule itself, so this file
-- does not affect it. It protects Supabase's Data API, which anyone holding the project's publishable key
-- can call: every table is locked by default, nobody outside the server can change data, and signed-in
-- golfers may only read their own league's records.
--
-- Safe to run again. The server applies it automatically each time it starts on Supabase, so tables
-- added later are locked too.  Manual run:  python -m golfleagueiq.supabase_setup

create or replace function public.current_golfer_id() returns integer
language sql stable security definer set search_path = '' as $$
  select id from public.golfers where auth_user_id = (select auth.uid())::text
$$;

create or replace function public.has_org_role(org integer, wanted text[]) returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from public.organization_memberships m
    where m.organization_id = org
      and m.golfer_id = public.current_golfer_id()
      and m.status <> 'inactive'
      and exists (select 1 from json_array_elements_text(m.roles::json) r where r = any(wanted))
  )
$$;

revoke execute on function public.current_golfer_id() from public, anon;
revoke execute on function public.has_org_role(integer, text[]) from public, anon;
grant execute on function public.current_golfer_id() to authenticated;
grant execute on function public.has_org_role(integer, text[]) to authenticated;

-- 1. lock every table: row level security on, no writes and no anonymous reads through the Data API
do $$
declare t text;
begin
  for t in select tablename from pg_tables where schemaname = 'public' loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke insert, update, delete, truncate, references, trigger on public.%I from anon, authenticated', t);
    execute format('revoke select on public.%I from anon', t);
  end loop;
end $$;

-- 2. signed-in golfers read their own league's playing data
do $$
declare t text;
begin
  foreach t in array array['events','event_registrations','rounds','competition_results','skins_results',
                           'seasons','recurring_schedules','organization_memberships']
  loop
    execute format('drop policy if exists %I on public.%I', t || '_member_read', t);
    execute format($p$create policy %I on public.%I for select to authenticated using (
      public.has_org_role(organization_id, array['league_admin','tournament_admin','handicap_admin','treasurer',
                                                 'scorekeeper','golfer','guest','spectator']))$p$, t || '_member_read', t);
  end loop;
end $$;

-- 3. money: league administrators and treasurers; each golfer also sees their own records
do $$
declare t text;
begin
  foreach t in array array['financial_transactions','payout_records','prize_pools']
  loop
    execute format('drop policy if exists %I on public.%I', t || '_treasurer_read', t);
    execute format($p$create policy %I on public.%I for select to authenticated using (
      public.has_org_role(organization_id, array['league_admin','treasurer']))$p$, t || '_treasurer_read', t);
  end loop;
end $$;

drop policy if exists financial_transactions_own on public.financial_transactions;
create policy financial_transactions_own on public.financial_transactions for select to authenticated
  using (golfer_id = public.current_golfer_id());
drop policy if exists payout_records_own on public.payout_records;
create policy payout_records_own on public.payout_records for select to authenticated
  using (golfer_id = public.current_golfer_id());

-- 4. personal statistics: the golfer, plus their own league's administrators
drop policy if exists player_statistics_own on public.player_statistics;
create policy player_statistics_own on public.player_statistics for select to authenticated
  using (golfer_id = public.current_golfer_id() or public.has_org_role(organization_id, array['league_admin']));

-- 5. golfer profiles: your own, plus League Administrators for their own members
drop policy if exists golfers_self on public.golfers;
create policy golfers_self on public.golfers for select to authenticated using (id = public.current_golfer_id());
drop policy if exists golfers_admin on public.golfers;
create policy golfers_admin on public.golfers for select to authenticated using (exists (
  select 1 from public.organization_memberships m
  where m.golfer_id = golfers.id and public.has_org_role(m.organization_id, array['league_admin'])));

-- Every other table (scores in progress, phone scoring links, messages, photos, notices, audit log,
-- handicap history, courses, ...) has no policy, so only GolfLeagueIQ's server can read it.
