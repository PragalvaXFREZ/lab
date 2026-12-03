-- The raw tables exactly as the kaizen-ingest contract states them.
-- The tests load this file only when migrations/001_raw.sql is not present yet.
-- When 001_raw.sql exists, run.py uses it and ignores this file.
create schema if not exists raw;

create table if not exists raw.line (
    source text not null,
    file text not null,
    line_no int not null,
    raw text not null,
    sha256 bytea not null,
    received_at timestamptz not null default now(),
    primary key (source, file, line_no)
);

create table if not exists raw.doc_version (
    id bigserial primary key,
    source text not null,
    path text not null,
    raw text not null,
    sha256 bytea not null,
    received_at timestamptz not null default now()
);

create table if not exists raw.inbox (
    id text primary key,
    source text not null,
    kind text,
    created_at timestamptz,
    client text,
    body jsonb,
    received_at timestamptz not null default now()
);

create table if not exists raw.manifest (
    id bigserial primary key,
    source text not null,
    body jsonb not null,
    reconciled bool not null,
    received_at timestamptz not null default now()
);

create table if not exists raw.source_status (
    source text primary key,
    last_success timestamptz
);
