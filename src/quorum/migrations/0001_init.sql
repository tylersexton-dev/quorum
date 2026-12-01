create extension if not exists vector;

create table documents (
    id text primary key,
    source_uri text unique not null,
    title text not null,
    sha256 text not null,
    access_level smallint not null check (access_level between 0 and 2),
    trust text not null check (trust in ('clean', 'suspect')),
    ingested_at timestamptz not null default now()
);

create table chunks (
    id text primary key,
    document_id text not null references documents on delete cascade,
    ordinal int not null,
    section_path text[] not null,
    content text not null,
    token_count int not null,
    access_level smallint not null check (access_level between 0 and 2),
    trust text not null check (trust in ('clean', 'suspect')),
    tsv tsvector generated always as (to_tsvector('english', content)) stored,
    unique (document_id, ordinal)
);

create index chunks_tsv_idx on chunks using gin (tsv);

create table embedders (
    name text primary key,
    dims int not null check (dims > 0)
);

create table chunk_embeddings (
    chunk_id text references chunks on delete cascade,
    embedder text references embedders,
    access_level smallint not null check (access_level between 0 and 2),
    embedding vector not null,
    primary key (chunk_id, embedder)
);

create table quarantine (
    source_uri text primary key,
    sha256 text not null,
    reasons text[] not null,
    detected_at timestamptz not null default now()
);

do $$
begin
    if not exists (select from pg_roles where rolname = 'quorum_reader') then
        create role quorum_reader nologin;
    end if;
exception
    when duplicate_object then null;
end
$$;

grant quorum_reader to current_user;

grant usage on schema public to quorum_reader;
grant select on documents, chunks, embedders, chunk_embeddings to quorum_reader;

alter table documents enable row level security;
alter table chunks enable row level security;
alter table chunk_embeddings enable row level security;

create policy clearance_reads on documents for select to quorum_reader
    using (access_level <= coalesce(nullif(current_setting('quorum.clearance', true), '')::int, -1));

create policy clearance_reads on chunks for select to quorum_reader
    using (access_level <= coalesce(nullif(current_setting('quorum.clearance', true), '')::int, -1));

create policy clearance_reads on chunk_embeddings for select to quorum_reader
    using (access_level <= coalesce(nullif(current_setting('quorum.clearance', true), '')::int, -1));
