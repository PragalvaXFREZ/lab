-- Raw layer: what the sources sent, exactly as sent. Append-only.
-- fact (002) and mart (003) are rebuilt from these tables alone.

create schema if not exists raw;

-- One line of an append-only .jsonl file. raw is text, not jsonb, because the
-- manifest check hashes the exact bytes.
create table if not exists raw.line (
    source      text        not null,
    file        text        not null,
    line_no     integer     not null check (line_no >= 1),
    raw         text        not null,
    sha256      bytea       not null,
    received_at timestamptz not null default now(),
    primary key (source, file, line_no)
);

-- One version of a file that the source rewrites whole. A new version is a new row.
create table if not exists raw.doc_version (
    id          bigserial   primary key,
    source      text        not null,
    path        text        not null,
    raw         text        not null,
    sha256      bytea       not null,
    received_at timestamptz not null default now()
);
create index if not exists doc_version_newest on raw.doc_version (source, path, id desc);

-- One inbox entry (the kaizen-box envelope). id is the idempotency key.
create table if not exists raw.inbox (
    id          text        primary key,
    source      text        not null,
    kind        text        not null,
    created_at  timestamptz not null,
    client      text,
    body        jsonb       not null,
    received_at timestamptz not null default now()
);

-- One end-of-cycle manifest and the verdict the server reached.
create table if not exists raw.manifest (
    id          bigserial   primary key,
    source      text        not null,
    body        jsonb       not null,
    reconciled  boolean     not null,
    received_at timestamptz not null default now()
);
create index if not exists manifest_newest on raw.manifest (source, id desc);

-- Last fully reconciled cycle per source. The freshness alert reads it.
create table if not exists raw.source_status (
    source       text        primary key,
    last_success timestamptz not null
);

-- The owner role runs the gateway. It keeps INSERT and SELECT on raw, and
-- UPDATE only on source_status. An owner can always grant itself a privilege
-- again, so this guards against a code mistake, not against the owner.
do $$
begin
    execute format('revoke update, delete, truncate on raw.line, raw.doc_version, raw.inbox, raw.manifest from %I', current_user);
    execute format('revoke delete, truncate on raw.source_status from %I', current_user);
end
$$;
