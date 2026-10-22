-- Data retention (Phase 10). See docs/privacy.md for the policy and the reasons behind each period.
--
--   * prediction logs without feedback are deleted after `requests_days`;
--   * the random browser id (client_id) is removed from requests and feedback after `client_id_days`
--     (it exists for abuse checks and for tying feedback to its estimate, both short-lived);
--   * free-text feedback notes are removed after `notes_days` (they may contain personal details
--     despite the warning on the form).
-- Feedback rows themselves (price, label type, ratio) and the requests they refer to are kept: they
-- are the evidence the review, calibration and monitoring jobs work from.
--
-- A function rather than a grant: the pipeline role can neither delete nor update these tables, and
-- keeps it that way. This function is the one controlled way to purge, and can be called by that role.

create function public.purge_old_data(
    requests_days int default 180,
    client_id_days int default 120,
    notes_days int default 90,
    dry_run boolean default false
)
returns table (requests_deleted bigint, client_ids_cleared bigint, notes_cleared bigint)
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
    deleted bigint;
    cleared_requests bigint;
    cleared_feedback bigint;
    cleared_notes bigint;
begin
    if requests_days < 30 or client_id_days < 30 or notes_days < 30 then
        raise exception 'retention periods must be at least 30 days (got %, %, %)',
            requests_days, client_id_days, notes_days;
    end if;

    if dry_run then
        select count(*) into deleted from public.raw_requests rr
        where rr.created_at < now() - make_interval(days => requests_days)
          and not exists (select 1 from public.feedback f where f.request_id = rr.request_id);
        -- requests that the real run deletes first are not counted again as cleared
        select count(*) into cleared_requests from public.raw_requests rr
        where rr.client_id is not null
          and rr.created_at < now() - make_interval(days => client_id_days)
          and (rr.created_at >= now() - make_interval(days => requests_days)
               or exists (select 1 from public.feedback f where f.request_id = rr.request_id));
        select count(*) into cleared_feedback from public.feedback
        where client_id is not null and created_at < now() - make_interval(days => client_id_days);
        select count(*) into cleared_notes from public.feedback
        where notes is not null and created_at < now() - make_interval(days => notes_days);
    else
        delete from public.raw_requests rr
        where rr.created_at < now() - make_interval(days => requests_days)
          and not exists (select 1 from public.feedback f where f.request_id = rr.request_id);
        get diagnostics deleted = row_count;

        update public.raw_requests set client_id = null
        where client_id is not null and created_at < now() - make_interval(days => client_id_days);
        get diagnostics cleared_requests = row_count;

        update public.feedback set client_id = null
        where client_id is not null and created_at < now() - make_interval(days => client_id_days);
        get diagnostics cleared_feedback = row_count;

        update public.feedback set notes = null
        where notes is not null and created_at < now() - make_interval(days => notes_days);
        get diagnostics cleared_notes = row_count;
    end if;

    return query select deleted, cleared_requests + cleared_feedback, cleared_notes;
end
$$;

comment on function public.purge_old_data(int, int, int, boolean) is
    'Retention: deletes old unreferenced requests, clears client ids and feedback notes. dry_run only counts.';

-- Supabase grants execute on new functions to its public roles by default: take that away.
revoke all on function public.purge_old_data(int, int, int, boolean) from public, anon, authenticated;
grant execute on function public.purge_old_data(int, int, int, boolean) to carprice_trainer;
