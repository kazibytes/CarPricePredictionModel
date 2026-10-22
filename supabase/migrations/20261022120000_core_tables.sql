-- Core tables for the car price service (Phase 5).
-- Apply with `supabase db push`, or paste into the Supabase SQL editor, in filename order.

-- Every prediction the API serves. Written by the API, read by the retraining pipeline.
create table public.raw_requests (
    id               bigint generated always as identity primary key,
    request_id       text             not null unique
                         check (request_id ~ '^req_[0-9a-f]{16}$'),
    client_id        text             check (char_length(client_id) <= 64),
    features         jsonb            not null check (jsonb_typeof(features) = 'object'),
    predicted_price  double precision not null check (predicted_price > 0),
    price_low        double precision not null,
    price_high       double precision not null,
    model_version    text             not null check (char_length(model_version) > 0),
    created_at       timestamptz      not null default now(),
    check (price_low <= predicted_price and predicted_price <= price_high)
);
comment on table public.raw_requests is
    'One row per /predict call. Prices are PKR asking-price estimates, unrounded. NOT training labels.';
create index raw_requests_created_at_idx    on public.raw_requests (created_at);
create index raw_requests_model_version_idx on public.raw_requests (model_version);
create index raw_requests_client_id_idx     on public.raw_requests (client_id) where client_id is not null;

-- What users say the price is. Only validated rows ever reach training.
create table public.feedback (
    id                   bigint generated always as identity primary key,
    feedback_id          text   not null unique check (feedback_id ~ '^fb_[0-9a-f]{16}$'),
    -- unique: a request can receive feedback only once (the API relies on this constraint)
    request_id           text   not null unique
                             references public.raw_requests (request_id) on delete restrict,
    client_id            text   check (char_length(client_id) <= 64),
    label_type           text   not null
                             check (label_type in ('sale_confirmed', 'user_estimate', 'listing_ask')),
    price_pkr            bigint not null check (price_pkr between 100000 and 500000000),
    notes                text   check (char_length(notes) <= 500),
    model_version        text   not null,
    predicted_price      double precision not null check (predicted_price > 0),
    ratio_to_prediction  double precision not null check (ratio_to_prediction > 0),
    status               text   not null default 'pending'
                             check (status in ('pending', 'accepted', 'quarantined', 'rejected')),
    reason_code          text,
    trust_score          real   check (trust_score between 0 and 1),
    reviewed_at          timestamptz,
    created_at           timestamptz not null default now()
);
comment on table public.feedback is
    'User-submitted prices. status is set by the retraining pipeline (stage S2 validation).';
create index feedback_status_idx     on public.feedback (status, created_at);
create index feedback_label_type_idx on public.feedback (label_type);

-- One row per retraining attempt.
create table public.training_runs (
    id                  bigint generated always as identity primary key,
    trigger             text not null check (trigger in ('schedule', 'manual', 'drift', 'threshold')),
    started_at          timestamptz not null default now(),
    finished_at         timestamptz,
    outcome             text not null default 'running'
                            check (outcome in ('running', 'succeeded', 'gated_out', 'failed')),
    data_snapshot_hash  text,
    git_sha             text,
    report_uri          text,
    details             jsonb not null default '{}'::jsonb,
    check (finished_at is null or finished_at >= started_at)
);

-- Which feedback rows each run consumed (makes consumption idempotent, no timestamp watermarks).
create table public.training_run_rows (
    run_id       bigint not null references public.training_runs (id) on delete cascade,
    feedback_id  bigint not null references public.feedback (id) on delete restrict,
    primary key (run_id, feedback_id)
);
create index training_run_rows_feedback_idx on public.training_run_rows (feedback_id);

-- Model registry. The serving model is the single row with status = 'champion'.
create table public.model_versions (
    version             text primary key check (char_length(version) > 0),
    status              text not null default 'candidate'
                            check (status in ('candidate', 'champion', 'archived', 'rejected')),
    s3_uri              text not null,
    data_snapshot_hash  text,
    git_sha             text,
    metrics             jsonb not null default '{}'::jsonb,
    created_at          timestamptz not null default now(),
    approved_by         text,
    approved_at         timestamptz,
    check (status <> 'champion' or approved_at is not null)
);
create unique index model_versions_single_champion_idx
    on public.model_versions (status) where status = 'champion';
