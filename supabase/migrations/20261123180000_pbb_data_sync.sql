-- Personal data backup and sync (docs/cloud-sync.md). The worker uploads the user's own tables (ledger, theses,
-- decisions, cases…) as encrypted, content-addressed blobs and records each snapshot as a version whose encrypted
-- manifest lists the blobs it uses. The server sees ciphertext, sizes and times only: blob ids are keyed hashes the
-- server cannot compute, and the data key never reaches it (it lives in the account vault, encrypted, and on each
-- computer). One machine at a time: a commit names the head it was based on and is refused ("conflict") when another
-- computer moved the head since; the worker then asks the user which side to keep. Nothing is ever overwritten:
-- every commit is a new version, and older versions are thinned by retention (pbb.data_retain).

create table pbb.data_meta (
  user_id uuid primary key references pbb.users (id) on delete cascade,
  key_check text not null check (key_check ~ '^[A-Za-z0-9_-]{16,64}$'),  -- tag of the data key: wrong key = refuse
  head_gen bigint,
  next_gen bigint not null default 1,
  recovery text check (recovery is null or length(recovery) between 16 and 1024),  -- data key under a recovery code
  updated_at timestamptz not null default now()
);

create table pbb.data_blob (
  user_id uuid not null references pbb.users (id) on delete cascade,
  id text not null check (id ~ '^[0-9a-f]{32}$'),
  body text not null check (length(body) between 16 and 4194304),
  created_at timestamptz not null default now(),
  primary key (user_id, id)
);

create table pbb.data_version (
  user_id uuid not null references pbb.users (id) on delete cascade,
  gen bigint not null check (gen > 0),
  kind text not null check (kind in ('auto', 'manual', 'restore', 'side')),
  created_at timestamptz not null default now(),
  device text,
  label text check (label is null or length(label) <= 80),
  bytes bigint not null check (bytes >= 0),
  manifest text not null check (length(manifest) between 16 and 4194304),
  primary key (user_id, gen)
);

create table pbb.data_ref (
  user_id uuid not null,
  gen bigint not null,
  blob_id text not null,
  primary key (user_id, gen, blob_id),
  foreign key (user_id, gen) references pbb.data_version (user_id, gen) on delete cascade
);
create index data_ref_blob on pbb.data_ref (user_id, blob_id);

alter table pbb.data_meta enable row level security;
alter table pbb.data_blob enable row level security;
alter table pbb.data_version enable row level security;
alter table pbb.data_ref enable row level security;

-- ---------------------------------------------------------------- helpers (not callable through the API)

-- Bytes the user's data occupies: blob bodies plus manifests (what the quota counts).
create or replace function pbb.data_usage(p_user uuid) returns bigint
language sql stable set search_path = '' as $$
  select coalesce((select sum(length(b.body)) from pbb.data_blob b where b.user_id = p_user), 0)
       + coalesce((select sum(length(v.manifest)) from pbb.data_version v where v.user_id = p_user), 0)
$$;

-- Blobs no version refers to. A blob younger than p_grace may belong to an upload whose commit has not arrived yet.
create or replace function pbb.data_gc(p_user uuid, p_grace interval) returns void
language sql volatile set search_path = '' as $$
  delete from pbb.data_blob b
   where b.user_id = p_user and b.created_at < now() - p_grace
     and not exists (select 1 from pbb.data_ref r where r.user_id = p_user and r.blob_id = b.id)
$$;

-- Retention, after every commit: the head; the 5 newest versions; the newest of each of the last 14 days and of each
-- of the last 6 months that have one; "side" versions (the copy a computer set aside in a conflict) for 30 days.
-- Then, while the data is above 150 MB, the oldest version that is not the head goes.
create or replace function pbb.data_retain(p_user uuid) returns void
language plpgsql volatile set search_path = '' as $$
declare
  head bigint;
  victim bigint;
begin
  select head_gen into head from pbb.data_meta where user_id = p_user;
  delete from pbb.data_version v
   where v.user_id = p_user and v.gen is distinct from head
     and v.gen not in (select x.gen from pbb.data_version x where x.user_id = p_user and x.kind <> 'side'
                        order by x.gen desc limit 5)
     and v.gen not in (select distinct on (date_trunc('day', x.created_at)) x.gen from pbb.data_version x
                        where x.user_id = p_user and x.kind <> 'side' and x.created_at > now() - interval '14 days'
                        order by date_trunc('day', x.created_at), x.gen desc)
     and v.gen not in (select distinct on (date_trunc('month', x.created_at)) x.gen from pbb.data_version x
                        where x.user_id = p_user and x.kind <> 'side' and x.created_at > now() - interval '6 months'
                        order by date_trunc('month', x.created_at), x.gen desc)
     and not (v.kind = 'side' and v.created_at > now() - interval '30 days');
  perform pbb.data_gc(p_user, interval '1 day');
  loop
    exit when pbb.data_usage(p_user) <= 150 * 1024 * 1024;
    select v.gen into victim from pbb.data_version v
     where v.user_id = p_user and v.gen is distinct from head order by v.gen limit 1;
    exit when victim is null;
    delete from pbb.data_version where user_id = p_user and gen = victim;
    perform pbb.data_gc(p_user, interval '1 day');
  end loop;
end $$;

create or replace function pbb.data_version_json(v pbb.data_version) returns json
language sql immutable set search_path = '' as $$
  select json_build_object('gen', v.gen, 'kind', v.kind, 'created_at', v.created_at, 'device', v.device,
                           'label', v.label, 'bytes', v.bytes)
$$;

-- ---------------------------------------------------------------- API (publishable key only)

-- Everything the worker needs to decide what to do: the key tag, the head, the versions kept and the quota.
create or replace function public.pbb_data_state(p_username text, p_device text, p_token text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  m pbb.data_meta;
begin
  select * into m from pbb.data_meta where user_id = uid;
  return json_build_object('ok', true, 'key_check', m.key_check, 'head', m.head_gen,
    'recovery', m.recovery is not null, 'bytes', pbb.data_usage(uid), 'limit', 150 * 1024 * 1024,
    'versions', coalesce((select json_agg(pbb.data_version_json(v) order by v.gen desc)
                            from pbb.data_version v where v.user_id = uid), '[]'::json));
end $$;

-- First use of the account's data area: records the tag of the data key. Another computer that got there first
-- keeps its tag; the answer says which one is in force.
create or replace function public.pbb_data_init(p_username text, p_device text, p_token text, p_key_check text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  cur text;
begin
  insert into pbb.data_meta (user_id, key_check) values (uid, p_key_check) on conflict (user_id) do nothing;
  select key_check into cur from pbb.data_meta where user_id = uid;
  if cur = p_key_check then
    perform pbb.log(p_username, p_device, 'data_init', true, null);
  end if;
  return json_build_object('ok', true, 'key_check', cur);
end $$;

-- Which of these blob ids the server does not have (so unchanged pages are never uploaded twice).
create or replace function public.pbb_data_missing(p_username text, p_device text, p_token text, p_ids json)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  if json_typeof(p_ids) is distinct from 'array' or json_array_length(p_ids) > 8192 then
    raise exception 'lista de blocos inválida' using errcode = '22023';
  end if;
  return json_build_object('ok', true, 'missing', coalesce((
    select json_agg(i.id order by i.id) from (select distinct value as id from json_array_elements_text(p_ids)) i
     where not exists (select 1 from pbb.data_blob b where b.user_id = uid and b.id = i.id)), '[]'::json));
end $$;

-- p_blobs: [{"id": "<32 hex>", "body": "<ciphertext>"}, ...], at most 64 and 8 MB per call. A blob already stored
-- is left as it is (same id = same content). Refused above 200 MB: retention keeps the data under 150 MB.
create or replace function public.pbb_data_put(p_username text, p_device text, p_token text, p_blobs json)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  n int;
begin
  if json_typeof(p_blobs) is distinct from 'array' or json_array_length(p_blobs) > 64
     or length(p_blobs::text) > 8 * 1024 * 1024 then
    raise exception 'lote de blocos inválido' using errcode = '22023';
  end if;
  insert into pbb.data_blob (user_id, id, body)
  select uid, it ->> 'id', it ->> 'body' from json_array_elements(p_blobs) it
  on conflict (user_id, id) do nothing;
  get diagnostics n = row_count;
  if pbb.data_usage(uid) > 200 * 1024 * 1024 then
    raise exception 'limite de espaço dos dados pessoais atingido' using errcode = '22023';
  end if;
  return json_build_object('ok', true, 'count', n);
end $$;

-- A new version. p_expected is the head this snapshot was based on (null: none); unless p_kind is 'side', the commit
-- is refused with code "conflict" when the head moved since. Every blob named in p_refs must already be stored.
create or replace function public.pbb_data_commit(p_username text, p_device text, p_token text, p_expected bigint,
  p_kind text, p_manifest text, p_refs json, p_bytes bigint, p_label text default null)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  m pbb.data_meta;
  g bigint;
begin
  if p_kind not in ('auto', 'manual', 'restore', 'side') or json_typeof(p_refs) is distinct from 'array'
     or json_array_length(p_refs) > 8192 then
    raise exception 'versão inválida' using errcode = '22023';
  end if;
  select * into m from pbb.data_meta where user_id = uid for update;
  if not found then
    raise exception 'área de dados não iniciada' using errcode = '22023';
  end if;
  if p_kind <> 'side' and m.head_gen is distinct from p_expected then
    return json_build_object('ok', false, 'code', 'conflict', 'head', m.head_gen,
      'error', 'outro computador enviou uma versão mais nova / another computer sent a newer version');
  end if;
  if exists (select 1 from json_array_elements_text(p_refs) r
              where not exists (select 1 from pbb.data_blob b where b.user_id = uid and b.id = r.value)) then
    raise exception 'blocos ausentes' using errcode = '22023';
  end if;
  g := m.next_gen;
  insert into pbb.data_version (user_id, gen, kind, device, label, bytes, manifest)
  values (uid, g, p_kind, left(p_device, 12), p_label, greatest(coalesce(p_bytes, 0), 0), p_manifest);
  insert into pbb.data_ref (user_id, gen, blob_id)
  select distinct uid, g, r.value from json_array_elements_text(p_refs) r;
  update pbb.data_meta set next_gen = g + 1, updated_at = now(),
                           head_gen = case when p_kind = 'side' then head_gen else g end
   where user_id = uid;
  perform pbb.data_retain(uid);
  return json_build_object('ok', true, 'gen', g, 'head', (select head_gen from pbb.data_meta where user_id = uid));
end $$;

create or replace function public.pbb_data_get(p_username text, p_device text, p_token text, p_gen bigint)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  v pbb.data_version;
begin
  select * into v from pbb.data_version where user_id = uid and gen = p_gen;
  if not found then
    return json_build_object('ok', false, 'code', 'not_found', 'error', 'versão não encontrada / version not found');
  end if;
  return (pbb.data_version_json(v)::jsonb || jsonb_build_object('ok', true, 'manifest', v.manifest))::json;
end $$;

-- At most 64 ids per call; ids the server does not have are simply absent from the answer.
create or replace function public.pbb_data_blobs(p_username text, p_device text, p_token text, p_ids json)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  if json_typeof(p_ids) is distinct from 'array' or json_array_length(p_ids) > 64 then
    raise exception 'lista de blocos inválida' using errcode = '22023';
  end if;
  return json_build_object('ok', true, 'blobs', coalesce((
    select json_agg(json_build_object('id', b.id, 'body', b.body) order by b.id) from pbb.data_blob b
     where b.user_id = uid and b.id in (select value from json_array_elements_text(p_ids))), '[]'::json));
end $$;

-- The data key wrapped under a recovery code the user keeps (null removes it).
create or replace function public.pbb_data_set_recovery(p_username text, p_device text, p_token text, p_recovery text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  update pbb.data_meta set recovery = p_recovery, updated_at = now() where user_id = uid;
  if not found then
    raise exception 'área de dados não iniciada' using errcode = '22023';
  end if;
  perform pbb.log(p_username, p_device, 'data_recovery', true, case when p_recovery is null then 'removed' else 'set' end);
  return json_build_object('ok', true);
end $$;

create or replace function public.pbb_data_recovery(p_username text, p_device text, p_token text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  perform pbb.log(p_username, p_device, 'data_recovery_read', true, null);
  return json_build_object('ok', true, 'recovery', (select recovery from pbb.data_meta where user_id = uid));
end $$;

-- Deletes every version, blob and the key tag of the account (the user turned cloud data off for good).
create or replace function public.pbb_data_purge(p_username text, p_device text, p_token text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  delete from pbb.data_version where user_id = uid;
  delete from pbb.data_blob where user_id = uid;
  delete from pbb.data_meta where user_id = uid;
  perform pbb.log(p_username, p_device, 'data_purge', true, null);
  return json_build_object('ok', true);
end $$;

-- ---------------------------------------------------------------- permissions

revoke all on all functions in schema pbb from public, anon, authenticated;
revoke all on function public.pbb_data_state(text, text, text), public.pbb_data_init(text, text, text, text),
  public.pbb_data_missing(text, text, text, json), public.pbb_data_put(text, text, text, json),
  public.pbb_data_commit(text, text, text, bigint, text, text, json, bigint, text),
  public.pbb_data_get(text, text, text, bigint), public.pbb_data_blobs(text, text, text, json),
  public.pbb_data_set_recovery(text, text, text, text), public.pbb_data_recovery(text, text, text),
  public.pbb_data_purge(text, text, text) from public, authenticated;
grant execute on function public.pbb_data_state(text, text, text), public.pbb_data_init(text, text, text, text),
  public.pbb_data_missing(text, text, text, json), public.pbb_data_put(text, text, text, json),
  public.pbb_data_commit(text, text, text, bigint, text, text, json, bigint, text),
  public.pbb_data_get(text, text, text, bigint), public.pbb_data_blobs(text, text, text, json),
  public.pbb_data_set_recovery(text, text, text, text), public.pbb_data_recovery(text, text, text),
  public.pbb_data_purge(text, text, text) to anon;
