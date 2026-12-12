-- GPT-Sjc — Migration 006: Anonymous answer feedback
--
-- Students rate grounded answers (helpful / not helpful) from the chat UI.
-- Rows are written only by the FastAPI backend (service role) via
-- POST /api/ask/feedback; the public has NO direct table access.
-- No user identity is collected. `comment` is optional free text,
-- sanitized and capped server-side; students must not put personal
-- details in it.
--
-- Rollback: DROP TABLE IF EXISTS public.answer_feedback;

create table public.answer_feedback (
    id                  uuid primary key default gen_random_uuid(),
    question            text not null check (char_length(question) between 1 and 1000),
    answer              text not null check (char_length(answer) between 1 and 4000),
    rating              text not null check (rating in ('up', 'down')),
    language            text not null default 'en'
                            check (language in ('en', 'ml', 'manglish')),
    abstained           boolean not null default false,
    cited_document_ids  uuid[] not null default '{}',
    comment             text check (comment is null or char_length(comment) <= 300),
    created_at          timestamptz not null default now()
);

create index answer_feedback_created_at_idx
    on public.answer_feedback (created_at desc);

create index answer_feedback_rating_idx
    on public.answer_feedback (rating, created_at desc);

-- ============================================================================
-- Row Level Security
-- ============================================================================
alter table public.answer_feedback enable row level security;

-- No anon policies: students interact only through the backend endpoint.
-- Admins (authenticated) may review feedback in the dashboard/SQL editor.
create policy "authenticated read answer_feedback"
    on public.answer_feedback
    for select
    to authenticated
    using (true);

create policy "authenticated insert answer_feedback"
    on public.answer_feedback
    for insert
    to authenticated
    with check (true);
