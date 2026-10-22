-- Least-privilege access. Supabase exposes the `public` schema over its REST API, so every table
-- gets row level security with NO policy for anon/authenticated: the public keys can read nothing.
-- The service connects as `carprice_api`, the pipeline as `carprice_trainer`; each can do only what
-- it needs. `postgres` and `service_role` bypass RLS as usual.
--
-- The roles are created NOLOGIN here (no secrets in migrations). Enable them once, by hand:
--   alter role carprice_api     login password '<generated>';
--   alter role carprice_trainer login password '<generated>';

do $$
begin
    if not exists (select from pg_roles where rolname = 'carprice_api') then
        create role carprice_api nologin;
    end if;
    if not exists (select from pg_roles where rolname = 'carprice_trainer') then
        create role carprice_trainer nologin;
    end if;
end
$$;

alter table public.raw_requests      enable row level security;
alter table public.feedback          enable row level security;
alter table public.training_runs     enable row level security;
alter table public.training_run_rows enable row level security;
alter table public.model_versions    enable row level security;

revoke all on public.raw_requests, public.feedback, public.training_runs,
              public.training_run_rows, public.model_versions
    from public, anon, authenticated;

grant usage on schema public to carprice_api, carprice_trainer;

-- API: append predictions and feedback, read them back, read the registry. No update/delete.
grant select, insert on public.raw_requests, public.feedback to carprice_api;
grant select         on public.model_versions                to carprice_api;

create policy api_insert_requests on public.raw_requests for insert to carprice_api
    with check (true);
create policy api_select_requests on public.raw_requests for select to carprice_api
    using (true);
create policy api_insert_feedback on public.feedback for insert to carprice_api
    with check (true);
create policy api_select_feedback on public.feedback for select to carprice_api
    using (true);
create policy api_select_models on public.model_versions for select to carprice_api
    using (true);

-- Pipeline: read what it trains from, review feedback (only the review columns), keep its own run
-- log, and manage the registry. It never inserts requests or feedback.
grant select on public.raw_requests, public.feedback, public.training_run_rows to carprice_trainer;
grant update (status, reason_code, trust_score, reviewed_at) on public.feedback to carprice_trainer;
grant select, insert, update on public.training_runs, public.model_versions to carprice_trainer;
grant insert on public.training_run_rows to carprice_trainer;

create policy trainer_select_requests on public.raw_requests for select to carprice_trainer
    using (true);
create policy trainer_select_feedback on public.feedback for select to carprice_trainer
    using (true);
create policy trainer_update_feedback on public.feedback for update to carprice_trainer
    using (true) with check (true);
create policy trainer_all_runs on public.training_runs for all to carprice_trainer
    using (true) with check (true);
create policy trainer_select_run_rows on public.training_run_rows for select to carprice_trainer
    using (true);
create policy trainer_insert_run_rows on public.training_run_rows for insert to carprice_trainer
    with check (true);
create policy trainer_all_models on public.model_versions for all to carprice_trainer
    using (true) with check (true);
