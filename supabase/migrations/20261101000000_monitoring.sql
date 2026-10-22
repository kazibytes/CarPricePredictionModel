-- Monitoring (Phase 9): per-request latency and a table of metrics written by the monitoring job.

-- How long the model took to answer, in milliseconds (server side, excludes network and cold start).
alter table public.raw_requests
    add column latency_ms integer check (latency_ms is null or latency_ms >= 0);

-- One row per metric per monitoring run. status: ok / warn / alert, 'insufficient' when there was too
-- little data to judge, 'info' for numbers that are only reported.
create table public.monitoring_metrics (
    id             bigint generated always as identity primary key,
    computed_at    timestamptz      not null default now(),
    window_start   timestamptz      not null,
    window_end     timestamptz      not null,
    model_version  text,
    metric         text             not null check (char_length(metric) between 1 and 120),
    value          double precision,
    status         text             not null
                       check (status in ('ok', 'warn', 'alert', 'insufficient', 'info')),
    details        jsonb            not null default '{}'::jsonb,
    unique (computed_at, metric),
    check (window_start <= window_end)
);
create index monitoring_metrics_metric_idx on public.monitoring_metrics (metric, computed_at desc);
create index monitoring_metrics_status_idx on public.monitoring_metrics (status, computed_at desc)
    where status in ('warn', 'alert');

alter table public.monitoring_metrics enable row level security;
revoke all on public.monitoring_metrics from public, anon, authenticated;
grant select, insert on public.monitoring_metrics to carprice_trainer;
create policy trainer_select_metrics on public.monitoring_metrics for select to carprice_trainer
    using (true);
create policy trainer_insert_metrics on public.monitoring_metrics for insert to carprice_trainer
    with check (true);

-- The latest value of every metric: what a dashboard or a quick SQL check wants.
create view public.monitoring_latest with (security_invoker = true) as
    select distinct on (metric)
           metric, value, status, model_version, computed_at, window_start, window_end, details
    from public.monitoring_metrics
    order by metric, computed_at desc;

revoke all on public.monitoring_latest from public, anon, authenticated;
grant select on public.monitoring_latest to carprice_trainer;
