-- Remote copy of the local time-series store (docs/tsstore-mirror.md, BACKLOG PL-2).
--
-- The partition files themselves are objects in the private Storage bucket named in pbb.ts_config (created by the
-- owner, not by this migration), under a random per-account prefix: <prefix>/<object id>. These tables are the small
-- catalogue next to them: one row per object, with its size, the SHA-256 of the stored bytes, the partition's metadata
-- (plain JSON for public datasets, ciphertext made by the worker for personal ones) and its state.
--
-- Nobody but the definer functions below touches the tables (RLS on, no policies, schema pbb not exposed), and no
-- role but service_role reaches the bucket (no storage.objects policy for it). The app never holds a Storage
-- credential: it asks the Edge Function pbb-tsstore for signed URLs, and that function (which holds the secret key)
-- asks pbb_ts_authorize, here, which object paths this session may upload, download or delete. Isolation between
-- accounts is therefore decided only in this file.
--
-- Rules:
--   * The mirror is off for an account until the administrator gives it a cap (pbb_admin_ts_set_cap); the project
--     has its own cap over all accounts (pbb.ts_config.project_cap_bytes). Every byte stored or reserved counts.
--   * Objects are immutable once stored. A row moves pending -> stored (only when Storage holds an object of exactly
--     the declared size) -> superseded (a newer version of the partition exists) -> retiring -> deleted.
--   * Nothing is deleted as a side effect. A client retires objects explicitly (logged, at most retire_daily_max per
--     24 hours per account); a retired object stays in Storage for retire_grace_days and can be brought back
--     (pbb_ts_unretire); only then may the Edge Function delete it, and the row becomes a tombstone only once
--     Storage no longer lists the object.

create table pbb.ts_config (
  id boolean primary key default true check (id),
  bucket text not null default 'pbb-tsstore' check (bucket ~ '^[a-z0-9][a-z0-9_-]{2,62}$'),
  project_cap_bytes bigint not null default 100000000000 check (project_cap_bytes >= 0),
  default_cap_bytes bigint not null default 0 check (default_cap_bytes >= 0),
  max_object_bytes bigint not null default 104857600 check (max_object_bytes between 1 and 5000000000),
  upload_ttl_s int not null default 3600 check (upload_ttl_s between 60 and 7200),
  download_ttl_s int not null default 600 check (download_ttl_s between 30 and 3600),
  retire_grace_days int not null default 7 check (retire_grace_days between 0 and 365),
  retire_daily_max int not null default 200 check (retire_daily_max between 0 and 100000),
  updated_at timestamptz not null default now()
);
insert into pbb.ts_config default values;

create table pbb.ts_account (
  user_id uuid primary key references pbb.users(id) on delete cascade,
  prefix text not null unique check (prefix ~ '^[0-9a-f]{32}$'),
  cap_bytes bigint check (cap_bytes >= 0),  -- null: pbb.ts_config.default_cap_bytes
  key_check text check (length(key_check) between 16 and 200),
  created_at timestamptz not null default now()
);

create sequence pbb.ts_seq;

create table pbb.ts_object (
  user_id uuid not null references pbb.ts_account(user_id) on delete cascade,
  object_id text not null check (object_id ~ '^[0-9a-f]{32}$'),
  kind text not null check (kind in ('plain', 'sealed')),
  bytes bigint not null check (bytes > 0),
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  meta text not null check (length(meta) between 2 and 8192),
  state text not null default 'pending' check (state in ('pending', 'stored', 'superseded', 'retiring', 'deleted')),
  retired_from text check (retired_from in ('pending', 'stored', 'superseded')),
  retire_reason text check (length(retire_reason) <= 200),
  seq bigint not null default nextval('pbb.ts_seq'),
  created_at timestamptz not null default now(),
  pending_until timestamptz,
  stored_at timestamptz,
  retired_at timestamptz,
  deleted_at timestamptz,
  device text,
  primary key (user_id, object_id)
);
create index ix_ts_object_seq on pbb.ts_object (user_id, seq);
create index ix_ts_object_retired on pbb.ts_object (user_id, retired_at) where retired_at is not null;

alter table pbb.ts_config enable row level security;
alter table pbb.ts_account enable row level security;
alter table pbb.ts_object enable row level security;

-- ---------------------------------------------------------------- helpers (no role but the definers reaches them)

-- Bytes an account holds or has reserved: everything that is (or may already be) in Storage.
create or replace function pbb.ts_used(p_user uuid) returns bigint
language sql stable set search_path = '' as $$
  select coalesce(sum(bytes), 0)::bigint from pbb.ts_object where user_id = p_user and state <> 'deleted'
$$;

create or replace function pbb.ts_project_used() returns bigint
language sql stable set search_path = '' as $$
  select coalesce(sum(bytes), 0)::bigint from pbb.ts_object where state <> 'deleted'
$$;

create or replace function pbb.ts_cap(p_user uuid) returns bigint
language sql stable set search_path = '' as $$
  select coalesce((select a.cap_bytes from pbb.ts_account a where a.user_id = p_user),
                  (select c.default_cap_bytes from pbb.ts_config c))
$$;

-- A JSON array of 1 to 64 object ids (32 lowercase hex characters) as text[], or raises 22023.
create or replace function pbb.ts_ids(p_ids json) returns text[]
language plpgsql immutable set search_path = '' as $$
declare
  res text[];
begin
  if p_ids is null or json_typeof(p_ids) <> 'array' or json_array_length(p_ids) not between 1 and 64 then
    raise exception 'lista de objetos invalida (1 a 64 ids)' using errcode = '22023';
  end if;
  select array_agg(v) into res from json_array_elements_text(p_ids) v;
  if exists (select 1 from unnest(res) v where v is null or v !~ '^[0-9a-f]{32}$') then
    raise exception 'id de objeto invalido' using errcode = '22023';
  end if;
  return res;
end $$;

-- Size of the object Storage holds at <prefix>/<id> in the configured bucket, or null when there is none.
-- Read-only: storage.objects is never written from SQL (Supabase: that leaves billed objects nobody can reach).
create or replace function pbb.ts_stored_size(p_prefix text, p_id text) returns bigint
language plpgsql stable set search_path = '' as $$
declare
  b text := (select bucket from pbb.ts_config);
  s bigint;
begin
  select (o.metadata->>'size')::bigint into s from storage.objects o
   where o.bucket_id = b and o.name = p_prefix || '/' || p_id;
  return s;
end $$;

create or replace function pbb.ts_view(o pbb.ts_object) returns json
language sql immutable set search_path = '' as $$
  select json_build_object('id', o.object_id, 'kind', o.kind, 'bytes', o.bytes, 'sha256', o.sha256, 'meta', o.meta,
                           'state', o.state, 'seq', o.seq, 'stored_at', o.stored_at, 'retired_at', o.retired_at,
                           'retire_reason', o.retire_reason)
$$;

-- The caller's account row, or a refusal: {ok: false, code: not_enabled | key_mismatch}.
create or replace function pbb.ts_refusal(p_user uuid, p_key_check text) returns json
language plpgsql stable set search_path = '' as $$
declare
  a pbb.ts_account;
begin
  if pbb.ts_cap(p_user) <= 0 then
    return json_build_object('ok', false, 'code', 'not_enabled',
      'error', 'copia remota nao habilitada para esta conta (peca ao administrador)');
  end if;
  select * into a from pbb.ts_account where user_id = p_user;
  if not found or a.key_check is null then
    return json_build_object('ok', false, 'code', 'not_initialised', 'error', 'copia remota ainda nao iniciada');
  end if;
  if a.key_check <> coalesce(p_key_check, '') then
    return json_build_object('ok', false, 'code', 'key_mismatch',
      'error', 'esta copia remota foi cifrada com outra chave');
  end if;
  return null;
end $$;

-- ---------------------------------------------------------------- API (publishable key)

-- Usage and limits of the caller's mirror; never another account's figures (the project's only as free room).
create or replace function public.pbb_ts_status(p_username text, p_device text, p_token text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  c pbb.ts_config;
  a pbb.ts_account;
  cap bigint;
begin
  select * into c from pbb.ts_config;
  select * into a from pbb.ts_account where user_id = uid;
  cap := pbb.ts_cap(uid);
  return json_build_object(
    'ok', true, 'enabled', cap > 0, 'initialised', a.key_check is not null, 'key_check', a.key_check,
    'cap_bytes', cap, 'used_bytes', pbb.ts_used(uid),
    'project_room_bytes', greatest(c.project_cap_bytes - pbb.ts_project_used(), 0),
    'max_object_bytes', c.max_object_bytes, 'retire_grace_days', c.retire_grace_days,
    'retire_daily_max', c.retire_daily_max,
    'counts', (select coalesce(json_object_agg(state, n), '{}'::json)
                 from (select state, count(*) n from pbb.ts_object where user_id = uid group by state) s),
    'last_seq', (select max(seq) from pbb.ts_object where user_id = uid));
end $$;

-- First use on an account: gives it its random prefix and records the tag of the mirror key the worker made
-- (the tag only lets a computer tell whether its key is the account's). A different tag is refused, never replaced.
create or replace function public.pbb_ts_init(p_username text, p_device text, p_token text, p_key_check text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  a pbb.ts_account;
begin
  if p_key_check is null or length(p_key_check) not between 16 and 200 then
    raise exception 'etiqueta de chave invalida' using errcode = '22023';
  end if;
  if pbb.ts_cap(uid) <= 0 then
    return pbb.ts_refusal(uid, p_key_check);
  end if;
  insert into pbb.ts_account (user_id, prefix) values (uid, encode(extensions.gen_random_bytes(16), 'hex'))
  on conflict (user_id) do nothing;
  select * into a from pbb.ts_account where user_id = uid for update;
  if a.key_check is null then
    update pbb.ts_account set key_check = p_key_check where user_id = uid;
    perform pbb.log(p_username, p_device, 'ts_init', true, null);
  elsif a.key_check <> p_key_check then
    perform pbb.log(p_username, p_device, 'ts_init', false, 'key_mismatch');
    return pbb.ts_refusal(uid, p_key_check);
  end if;
  return json_build_object('ok', true);
end $$;

-- Reserve room for objects about to be uploaded. p_items: [{"id", "kind", "bytes", "sha256", "meta"}].
-- Per item: "upload" (reserved, or still pending: ask the Edge Function for an upload URL), "present" (already
-- stored with this content), "conflict" (the id is taken by other content or is being retired), "quota" (no room
-- under the account's or the project's cap) or "too_large". Nothing is stored before pbb_ts_commit.
create or replace function public.pbb_ts_begin(p_username text, p_device text, p_token text, p_key_check text,
                                               p_items json)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  refusal json := pbb.ts_refusal(uid, p_key_check);
  c pbb.ts_config;
  cur pbb.ts_object;
  it json;
  room bigint;
  n bigint;
  res json[] := '{}';
  status text;
begin
  if refusal is not null then
    return refusal;
  end if;
  if p_items is null or json_typeof(p_items) <> 'array' or json_array_length(p_items) not between 1 and 64 then
    raise exception 'lista de objetos invalida (1 a 64 itens)' using errcode = '22023';
  end if;
  for it in select * from json_array_elements(p_items) loop
    if json_typeof(it) <> 'object' or coalesce(it->>'id', '') !~ '^[0-9a-f]{32}$'
       or coalesce(it->>'kind', '') not in ('plain', 'sealed') or coalesce(it->>'sha256', '') !~ '^[0-9a-f]{64}$'
       or coalesce(it->>'bytes', '') !~ '^[1-9][0-9]{0,15}$' or length(coalesce(it->>'meta', '')) not between 2 and 8192 then
      raise exception 'objeto invalido' using errcode = '22023';
    end if;
  end loop;
  -- One reservation at a time over the whole project, so two calls cannot both take the last free bytes.
  select * into c from pbb.ts_config for update;
  perform 1 from pbb.ts_account where user_id = uid for update;
  room := least(pbb.ts_cap(uid) - pbb.ts_used(uid), c.project_cap_bytes - pbb.ts_project_used());
  for it in select * from json_array_elements(p_items) loop
    n := (it->>'bytes')::bigint;
    select * into cur from pbb.ts_object where user_id = uid and object_id = it->>'id';
    if found then
      if cur.sha256 <> it->>'sha256' or cur.bytes <> n or cur.kind <> it->>'kind' or cur.state in ('retiring', 'deleted') then
        status := 'conflict';
      elsif cur.state = 'pending' then
        update pbb.ts_object set pending_until = now() + make_interval(secs => c.upload_ttl_s), meta = it->>'meta',
                                 device = left(p_device, 12)
         where user_id = uid and object_id = cur.object_id;
        status := 'upload';
      else
        status := 'present';
      end if;
    elsif n > c.max_object_bytes then
      status := 'too_large';
    elsif n > room then
      status := 'quota';
    else
      insert into pbb.ts_object (user_id, object_id, kind, bytes, sha256, meta, pending_until, device)
      values (uid, it->>'id', it->>'kind', n, it->>'sha256', it->>'meta',
              now() + make_interval(secs => c.upload_ttl_s), left(p_device, 12));
      room := room - n;
      status := 'upload';
    end if;
    res := res || json_build_object('id', it->>'id', 'status', status);
  end loop;
  return json_build_object('ok', true, 'items', array_to_json(res), 'used_bytes', pbb.ts_used(uid),
                           'cap_bytes', pbb.ts_cap(uid));
end $$;

-- Mark uploaded objects stored: only when Storage holds an object of exactly the reserved size at the account's path
-- ("missing" / "size_mismatch" otherwise: upload again, the reservation stays). "present" for one already stored.
create or replace function public.pbb_ts_commit(p_username text, p_device text, p_token text, p_ids json)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  ids text[] := pbb.ts_ids(p_ids);
  pfx text := (select prefix from pbb.ts_account where user_id = uid);
  cur pbb.ts_object;
  i text;
  size bigint;
  status text;
  res json[] := '{}';
  n int := 0;
begin
  foreach i in array ids loop
    select * into cur from pbb.ts_object where user_id = uid and object_id = i for update;
    if not found then
      status := 'unknown';
    elsif cur.state <> 'pending' then
      status := case when cur.state in ('stored', 'superseded') then 'present' else 'conflict' end;
    else
      size := pbb.ts_stored_size(pfx, i);
      if size is null then
        status := 'missing';
      elsif size <> cur.bytes then
        status := 'size_mismatch';
      else
        update pbb.ts_object set state = 'stored', stored_at = now(), pending_until = null, seq = nextval('pbb.ts_seq')
         where user_id = uid and object_id = i;
        status := 'stored';
        n := n + 1;
      end if;
    end if;
    res := res || json_build_object('id', i, 'status', status);
  end loop;
  return json_build_object('ok', true, 'items', array_to_json(res), 'stored', n);
end $$;

-- What changed since a cursor (the seq of the last row seen), oldest change first; pending rows are not listed.
create or replace function public.pbb_ts_list(p_username text, p_device text, p_token text, p_since bigint default 0,
                                              p_limit int default 500)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  lim int := least(greatest(coalesce(p_limit, 500), 1), 1000);
  since bigint := coalesce(p_since, 0);
  upto bigint;
  page json;
  top bigint;
  cnt int;
begin
  -- the seq of the lim-th change after the cursor bounds the page (null: fewer than lim are left)
  select s.seq into upto from pbb.ts_object s where s.user_id = uid and s.state <> 'pending' and s.seq > since
   order by s.seq offset lim - 1 limit 1;
  select coalesce(json_agg(pbb.ts_view(t) order by t.seq), '[]'::json), max(t.seq), count(*)
    into page, top, cnt
    from pbb.ts_object t
   where t.user_id = uid and t.state <> 'pending' and t.seq > since and t.seq <= coalesce(upto, 9223372036854775807);
  return json_build_object('ok', true, 'items', page, 'next', coalesce(top, since), 'more', upto is not null);
end $$;

-- stored <-> superseded (a newer version of the partition exists / the correction was undone). Not a deletion.
create or replace function public.pbb_ts_mark(p_username text, p_device text, p_token text, p_ids json, p_state text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  ids text[] := pbb.ts_ids(p_ids);
  n int;
begin
  if p_state is null or p_state not in ('stored', 'superseded') then
    raise exception 'estado invalido' using errcode = '22023';
  end if;
  update pbb.ts_object set state = p_state, seq = nextval('pbb.ts_seq')
   where user_id = uid and object_id = any(ids) and state in ('stored', 'superseded') and state <> p_state;
  get diagnostics n = row_count;
  return json_build_object('ok', true, 'count', n);
end $$;

-- Explicit, logged request to delete objects later: they stay in Storage, restorable with pbb_ts_unretire, for
-- retire_grace_days (none for a reservation that was never stored). At most retire_daily_max per account in any 24
-- hours: above that the whole call is refused, so a confused client cannot empty the mirror.
create or replace function public.pbb_ts_retire(p_username text, p_device text, p_token text, p_ids json,
                                                p_reason text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  ids text[] := pbb.ts_ids(p_ids);
  c pbb.ts_config;
  recent int;
  n int;
begin
  if p_reason is null or p_reason !~ '^(superseded|dropped|abandoned|user)(:[ -~]{0,180})?$' then
    raise exception 'motivo invalido (superseded, dropped, abandoned ou user)' using errcode = '22023';
  end if;
  select * into c from pbb.ts_config;
  perform 1 from pbb.ts_account where user_id = uid for update;
  select count(*) into recent from pbb.ts_object where user_id = uid and retired_at > now() - interval '24 hours';
  select count(*) into n from pbb.ts_object
   where user_id = uid and object_id = any(ids) and state in ('pending', 'stored', 'superseded');
  if recent + n > c.retire_daily_max then
    perform pbb.log(p_username, p_device, 'ts_retire', false, 'limite diario: ' || n || ' pedidos, ' || recent || ' em 24 h');
    return json_build_object('ok', false, 'code', 'retire_limit',
      'error', 'limite diario de remocoes da copia remota atingido');
  end if;
  update pbb.ts_object set retired_from = state, state = 'retiring', retired_at = now(), retire_reason = p_reason,
                           seq = nextval('pbb.ts_seq')
   where user_id = uid and object_id = any(ids) and state in ('pending', 'stored', 'superseded');
  get diagnostics n = row_count;
  perform pbb.log(p_username, p_device, 'ts_retire', true, n || ' objetos: ' || p_reason);
  return json_build_object('ok', true, 'count', n);
end $$;

-- Undo a retirement while the object is still in Storage.
create or replace function public.pbb_ts_unretire(p_username text, p_device text, p_token text, p_ids json)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  ids text[] := pbb.ts_ids(p_ids);
  n int;
begin
  update pbb.ts_object set state = retired_from, retired_from = null, retired_at = null, retire_reason = null,
                           seq = nextval('pbb.ts_seq')
   where user_id = uid and object_id = any(ids) and state = 'retiring';
  get diagnostics n = row_count;
  perform pbb.log(p_username, p_device, 'ts_unretire', true, n || ' objetos');
  return json_build_object('ok', true, 'count', n);
end $$;

-- ---------------------------------------------------------------- Edge Function pbb-tsstore (secret key only)

-- Which Storage paths this session may act on. p_op: "upload" (its pending reservations), "download" (its objects
-- still in Storage) or "purge" (its retired objects past the grace period). Ids of other accounts, unknown ids and ids
-- in another state are simply left out. The Edge Function signs URLs (or deletes) for exactly these paths.
create or replace function public.pbb_ts_authorize(p_username text, p_device text, p_token text, p_op text, p_ids json)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  ids text[] := pbb.ts_ids(p_ids);
  c pbb.ts_config;
  a pbb.ts_account;
  items json;
begin
  if p_op is null or p_op not in ('upload', 'download', 'purge') then
    raise exception 'operacao invalida' using errcode = '22023';
  end if;
  select * into c from pbb.ts_config;
  select * into a from pbb.ts_account where user_id = uid;
  if not found then
    return json_build_object('ok', true, 'bucket', c.bucket, 'ttl', 0, 'items', '[]'::json);
  end if;
  select coalesce(json_agg(json_build_object('id', o.object_id, 'path', a.prefix || '/' || o.object_id, 'bytes', o.bytes)
                           order by o.object_id), '[]'::json) into items
    from pbb.ts_object o
   where o.user_id = uid and o.object_id = any(ids)
     and case p_op
           when 'upload' then o.state = 'pending' and o.pending_until > now()
           when 'download' then o.state in ('stored', 'superseded', 'retiring')
           else o.state = 'retiring'
                and (o.retired_from = 'pending' or o.retired_at < now() - make_interval(days => c.retire_grace_days))
         end;
  if p_op = 'purge' and json_array_length(items) > 0 then
    perform pbb.log(p_username, p_device, 'ts_purge', true, json_array_length(items) || ' objetos autorizados');
  end if;
  return json_build_object('ok', true, 'bucket', c.bucket,
                           'ttl', case when p_op = 'upload' then c.upload_ttl_s else c.download_ttl_s end, 'items', items);
end $$;

-- After the Edge Function deleted objects: retired rows whose object Storage no longer lists become tombstones
-- (kept, so every computer learns of the deletion through pbb_ts_list) and stop counting against the caps.
create or replace function public.pbb_ts_purged(p_username text, p_device text, p_token text, p_ids json)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  ids text[] := pbb.ts_ids(p_ids);
  pfx text := (select prefix from pbb.ts_account where user_id = uid);
  n int;
begin
  update pbb.ts_object set state = 'deleted', deleted_at = now(), seq = nextval('pbb.ts_seq')
   where user_id = uid and object_id = any(ids) and state = 'retiring'
     and pbb.ts_stored_size(pfx, object_id) is null;
  get diagnostics n = row_count;
  perform pbb.log(p_username, p_device, 'ts_purged', true, n || ' objetos');
  return json_build_object('ok', true, 'count', n);
end $$;

-- ---------------------------------------------------------------- administrator

-- Turn the mirror on for an account (p_cap_bytes > 0), change its cap, or turn it off (0: nothing new is accepted;
-- what is stored stays). null goes back to pbb.ts_config.default_cap_bytes.
create or replace function public.pbb_admin_ts_set_cap(p_admin text, p_device text, p_token text, p_username text,
                                                       p_cap_bytes bigint)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  aid uuid := pbb.admin_id(p_admin, p_device, p_token);
  uid uuid;
begin
  select id into uid from pbb.users where lower(username) = lower(p_username);
  if not found then
    raise exception 'usuario desconhecido' using errcode = '22023';
  end if;
  if p_cap_bytes is not null and p_cap_bytes < 0 then
    raise exception 'limite invalido' using errcode = '22023';
  end if;
  insert into pbb.ts_account (user_id, prefix, cap_bytes)
  values (uid, encode(extensions.gen_random_bytes(16), 'hex'), p_cap_bytes)
  on conflict (user_id) do update set cap_bytes = excluded.cap_bytes;
  perform pbb.log(p_username, null, 'ts_cap', true, coalesce(p_cap_bytes::text, 'padrao') || ' bytes, por ' || p_admin);
  return json_build_object('ok', true, 'cap_bytes', pbb.ts_cap(uid));
end $$;

-- Usage of every account with a mirror, and the project's caps.
create or replace function public.pbb_admin_ts_usage(p_admin text, p_device text, p_token text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  aid uuid := pbb.admin_id(p_admin, p_device, p_token);
  c pbb.ts_config;
begin
  select * into c from pbb.ts_config;
  return json_build_object(
    'bucket', c.bucket, 'project_cap_bytes', c.project_cap_bytes, 'project_used_bytes', pbb.ts_project_used(),
    'default_cap_bytes', c.default_cap_bytes,
    'accounts', (select coalesce(json_agg(json_build_object(
                   'username', u.username, 'cap_bytes', pbb.ts_cap(a.user_id), 'used_bytes', pbb.ts_used(a.user_id),
                   'objects', (select count(*) from pbb.ts_object o where o.user_id = a.user_id and o.state <> 'deleted'),
                   'initialised', a.key_check is not null) order by u.username), '[]'::json)
                   from pbb.ts_account a join pbb.users u on u.id = a.user_id));
end $$;

-- ---------------------------------------------------------------- grants

revoke all on function pbb.ts_used(uuid), pbb.ts_project_used(), pbb.ts_cap(uuid), pbb.ts_ids(json),
  pbb.ts_stored_size(text, text), pbb.ts_view(pbb.ts_object), pbb.ts_refusal(uuid, text)
  from public, anon, authenticated;

revoke all on function public.pbb_ts_status(text, text, text), public.pbb_ts_init(text, text, text, text),
  public.pbb_ts_begin(text, text, text, text, json), public.pbb_ts_commit(text, text, text, json),
  public.pbb_ts_list(text, text, text, bigint, int), public.pbb_ts_mark(text, text, text, json, text),
  public.pbb_ts_retire(text, text, text, json, text), public.pbb_ts_unretire(text, text, text, json),
  public.pbb_admin_ts_set_cap(text, text, text, text, bigint), public.pbb_admin_ts_usage(text, text, text)
  from public, authenticated;
grant execute on function public.pbb_ts_status(text, text, text), public.pbb_ts_init(text, text, text, text),
  public.pbb_ts_begin(text, text, text, text, json), public.pbb_ts_commit(text, text, text, json),
  public.pbb_ts_list(text, text, text, bigint, int), public.pbb_ts_mark(text, text, text, json, text),
  public.pbb_ts_retire(text, text, text, json, text), public.pbb_ts_unretire(text, text, text, json),
  public.pbb_admin_ts_set_cap(text, text, text, text, bigint), public.pbb_admin_ts_usage(text, text, text)
  to anon;

-- Only the Edge Function (secret key = service_role) reaches these two: they hand out Storage paths.
revoke all on function public.pbb_ts_authorize(text, text, text, text, json), public.pbb_ts_purged(text, text, text, json)
  from public, anon, authenticated;
grant execute on function public.pbb_ts_authorize(text, text, text, text, json), public.pbb_ts_purged(text, text, text, json)
  to service_role;
