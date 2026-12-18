-- GolfLeagueIQ Row Level Security (architecture section 19, "Supabase RLS: league data isolation").
-- Defense in depth: the FastAPI layer already enforces these rules; RLS also protects
-- any direct Supabase (PostgREST / Realtime) access from the browser.
-- Apply after the tables exist:  psql "$DATABASE_URL" -f supabase/rls_policies.sql

create or replace function public.current_golfer_id() returns integer
language sql stable security definer as $$
  select id from public.golfers where auth_user_id = auth.uid()::text
$$;

create or replace function public.has_org_role(org integer, wanted text[]) returns boolean
language sql stable security definer as $$
  select exists (
    select 1 from public.organization_memberships m
    where m.organization_id = org
      and m.golfer_id = public.current_golfer_id()
      and m.status <> 'inactive'
      and exists (select 1 from json_array_elements_text(m.roles::json) r where r = any(wanted))
  )
$$;

-- every role of a league may read its league data
do $$
declare t text;
begin
  foreach t in array array['events','event_registrations','rounds','competition_results','skins_results',
                           'seasons','recurring_schedules','organization_memberships']
  loop
    execute format('alter table public.%I enable row level security', t);
    execute format($p$create policy %I on public.%I for select using (
      public.has_org_role(organization_id, array['league_admin','tournament_admin','handicap_admin','treasurer',
                                                 'scorekeeper','golfer','guest','spectator']))$p$, t || '_member_read', t);
  end loop;
end $$;

-- money: league admin / treasurer only; a golfer sees their own records
do $$
declare t text;
begin
  foreach t in array array['financial_transactions','payout_records','prize_pools']
  loop
    execute format('alter table public.%I enable row level security', t);
    execute format($p$create policy %I on public.%I for select using (
      public.has_org_role(organization_id, array['league_admin','treasurer']))$p$, t || '_treasurer_read', t);
  end loop;
end $$;

create policy financial_transactions_own on public.financial_transactions for select
  using (golfer_id = public.current_golfer_id());
create policy payout_records_own on public.payout_records for select
  using (golfer_id = public.current_golfer_id());

-- personal statistics are private to the golfer, plus their own league's admins
alter table public.player_statistics enable row level security;
create policy player_statistics_own on public.player_statistics for select
  using (golfer_id = public.current_golfer_id() or public.has_org_role(organization_id, array['league_admin']));

-- golfers: read your own profile; league admins read profiles of their members
alter table public.golfers enable row level security;
create policy golfers_self on public.golfers for select using (id = public.current_golfer_id());
create policy golfers_admin on public.golfers for select using (exists (
  select 1 from public.organization_memberships m
  where m.golfer_id = golfers.id and public.has_org_role(m.organization_id, array['league_admin'])));

-- phone scoring links are secrets: no policy, so only the FastAPI service can read them
alter table public.scoring_links enable row level security;
-- substitutes, message board and photos: read and written only through the FastAPI service, which checks the league
alter table public.substitute_requests enable row level security;
alter table public.league_messages enable row level security;
alter table public.league_photos enable row level security;

-- all writes go through the FastAPI service (service-role key), so no insert/update policies are granted.
