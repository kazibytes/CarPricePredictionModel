-- Convenience views for the retraining pipeline. security_invoker makes them respect the caller's
-- RLS and grants instead of the view owner's.

-- Feedback that stage S2 rejected or set aside, for manual review.
create view public.feedback_quarantine with (security_invoker = true) as
    select f.id, f.feedback_id, f.request_id, f.label_type, f.price_pkr, f.ratio_to_prediction,
           f.status, f.reason_code, f.trust_score, f.created_at, r.features
    from public.feedback f
    join public.raw_requests r using (request_id)
    where f.status in ('quarantined', 'rejected');

-- Accepted feedback not yet consumed by a successful training run (the retrain trigger counts these).
create view public.training_candidates with (security_invoker = true) as
    select f.id, f.feedback_id, f.request_id, f.label_type, f.price_pkr, f.created_at, r.features
    from public.feedback f
    join public.raw_requests r using (request_id)
    where f.status = 'accepted'
      and not exists (
          select 1
          from public.training_run_rows trr
          join public.training_runs tr on tr.id = trr.run_id
          where trr.feedback_id = f.id and tr.outcome = 'succeeded'
      );

revoke all on public.feedback_quarantine, public.training_candidates from public, anon, authenticated;
grant select on public.feedback_quarantine, public.training_candidates to carprice_trainer;
