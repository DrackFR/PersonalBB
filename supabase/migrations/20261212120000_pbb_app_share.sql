-- PBQuant apps shared with named colleagues (docs/pbquant-sharing.md). The owner uploads the project archive of a
-- published app (.pbqz, base64) with a list of recipient usernames; only the owner and those recipients can download
-- it, and the owner can update it (new version), add or remove recipients or withdraw it. A recipient installs it as
-- a received project that stays unrunnable until accepted (pbq_projects.accept_project), then publishes it and pins it
-- to the Launchpad on their own computer.
--
-- Access is enforced here, by the session of the caller: there is no public link and no listing of other users'
-- shares. The archive is stored as sent (not end-to-end encrypted): like the account itself, it trusts the accounts
-- server. Limits per owner: 20 shares, 9 MB per archive, 60 MB in all, 50 recipients per share.

create table pbb.app_share (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references pbb.users (id) on delete cascade,
  title text not null check (length(title) between 1 and 120),
  description text not null default '' check (length(description) <= 2000),
  notebook text not null check (length(notebook) between 1 and 200),
  body text not null check (length(body) between 16 and 12582912),     -- base64 of the archive (≤ 9 MB)
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),             -- of the archive bytes, checked by the recipient
  bytes bigint not null check (bytes between 1 and 9437184),
  version int not null default 1 check (version > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index app_share_owner on pbb.app_share (owner_id);

create table pbb.app_share_to (
  share_id uuid not null references pbb.app_share (id) on delete cascade,
  user_id uuid not null references pbb.users (id) on delete cascade,
  added_at timestamptz not null default now(),
  fetched_version int,
  fetched_at timestamptz,
  primary key (share_id, user_id)
);
create index app_share_to_user on pbb.app_share_to (user_id);

alter table pbb.app_share enable row level security;
alter table pbb.app_share_to enable row level security;

-- ---------------------------------------------------------------- helpers (not callable through the API)

-- Recipient usernames as active user ids. Raises 22023 for a malformed list; unknown or disabled names come back in
-- `unknown` (the caller refuses the whole call), the owner's own name is dropped.
create or replace function pbb.share_recipients(p_owner uuid, p_names json, out ids uuid[], out unknown text[])
language plpgsql stable set search_path = '' as $$
declare
  n text;
  uid uuid;
begin
  ids := '{}';
  unknown := '{}';
  if p_names is null or json_typeof(p_names) <> 'array' then
    raise exception 'recipients must be a list of usernames' using errcode = '22023';
  end if;
  if json_array_length(p_names) > 50 then
    raise exception 'at most 50 recipients' using errcode = '22023';
  end if;
  for n in select json_array_elements_text(p_names) loop
    if n is null or n !~ '^[A-Za-z0-9._-]{3,32}$' then
      unknown := unknown || coalesce(n, '');
      continue;
    end if;
    select u.id into uid from pbb.users u where lower(u.username) = lower(n) and not u.disabled;
    if uid is null then
      unknown := unknown || n;
    elsif uid <> p_owner and not uid = any (ids) then
      ids := ids || uid;
    end if;
    uid := null;
  end loop;
end $$;

create or replace function pbb.share_recipients_json(p_share uuid) returns json
language sql stable set search_path = '' as $$
  select coalesce(json_agg(json_build_object('username', u.username, 'display', u.display_name,
                                             'fetched_version', t.fetched_version, 'fetched_at', t.fetched_at)
                           order by lower(u.username)), '[]'::json)
    from pbb.app_share_to t join pbb.users u on u.id = t.user_id
   where t.share_id = p_share
$$;

-- ---------------------------------------------------------------- API (publishable key only)

-- Creates a share (p_share null) or replaces one of the caller's: new archive, version + 1, recipient list replaced
-- (people removed lose access at once). Refusals: unknown_recipient, no_recipient, quota, not_found.
create or replace function public.pbb_share_put(p_username text, p_device text, p_token text, p_share uuid,
  p_title text, p_description text, p_notebook text, p_body text, p_sha256 text, p_bytes bigint, p_recipients json)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  r record;
  sid uuid := p_share;
  ver int;
  used bigint;
begin
  select * into r from pbb.share_recipients(uid, p_recipients);
  if cardinality(r.unknown) > 0 then
    perform pbb.log(p_username, p_device, 'share_put', false, 'unknown_recipient');
    return json_build_object('ok', false, 'code', 'unknown_recipient', 'unknown', to_json(r.unknown),
      'error', 'usuário(s) não encontrado(s) / user(s) not found: ' || array_to_string(r.unknown, ', '));
  end if;
  if cardinality(r.ids) = 0 then
    return json_build_object('ok', false, 'code', 'no_recipient',
      'error', 'escolha pelo menos um colega / choose at least one colleague');
  end if;
  if sid is not null and not exists (select 1 from pbb.app_share s where s.id = sid and s.owner_id = uid) then
    perform pbb.log(p_username, p_device, 'share_put', false, 'not_found');
    return json_build_object('ok', false, 'code', 'not_found', 'error', 'compartilhamento não encontrado / share not found');
  end if;
  if sid is null and (select count(*) from pbb.app_share s where s.owner_id = uid) >= 20 then
    return json_build_object('ok', false, 'code', 'quota', 'error', 'limite de 20 apps compartilhados / limit of 20 shared apps');
  end if;
  select coalesce(sum(length(s.body)), 0) into used from pbb.app_share s where s.owner_id = uid and s.id is distinct from sid;
  if used + length(coalesce(p_body, '')) > 60 * 1024 * 1024 then
    return json_build_object('ok', false, 'code', 'quota', 'error', 'limite de 60 MB em apps compartilhados / 60 MB limit for shared apps');
  end if;
  if sid is null then
    insert into pbb.app_share (owner_id, title, description, notebook, body, sha256, bytes)
    values (uid, p_title, coalesce(p_description, ''), p_notebook, p_body, p_sha256, p_bytes)
    returning id, version into sid, ver;
  else
    update pbb.app_share set title = p_title, description = coalesce(p_description, ''), notebook = p_notebook,
           body = p_body, sha256 = p_sha256, bytes = p_bytes, version = version + 1, updated_at = now()
     where id = sid returning version into ver;
    delete from pbb.app_share_to t where t.share_id = sid and not t.user_id = any (r.ids);
  end if;
  insert into pbb.app_share_to (share_id, user_id) select sid, x from unnest(r.ids) x on conflict do nothing;
  perform pbb.log(p_username, p_device, 'share_put', true, sid::text);
  return json_build_object('ok', true, 'id', sid, 'version', ver, 'recipients', pbb.share_recipients_json(sid));
end $$;

-- The caller's shares (with who has fetched which version) and the shares addressed to the caller, without archives.
create or replace function public.pbb_share_list(p_username text, p_device text, p_token text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  return json_build_object('ok', true,
    'mine', coalesce((select json_agg(json_build_object('id', s.id, 'title', s.title, 'description', s.description,
              'notebook', s.notebook, 'bytes', s.bytes, 'version', s.version, 'created_at', s.created_at,
              'updated_at', s.updated_at, 'recipients', pbb.share_recipients_json(s.id)) order by s.updated_at desc)
            from pbb.app_share s where s.owner_id = uid), '[]'::json),
    'inbox', coalesce((select json_agg(json_build_object('id', s.id, 'owner', o.username, 'owner_display', o.display_name,
              'title', s.title, 'description', s.description, 'notebook', s.notebook, 'bytes', s.bytes,
              'sha256', s.sha256, 'version', s.version, 'updated_at', s.updated_at, 'added_at', t.added_at,
              'fetched_version', t.fetched_version) order by s.updated_at desc)
            from pbb.app_share_to t join pbb.app_share s on s.id = t.share_id join pbb.users o on o.id = s.owner_id
           where t.user_id = uid and not o.disabled), '[]'::json));
end $$;

-- The archive, for its owner or one of its recipients (anyone else gets not_found, as for an id that does not exist).
create or replace function public.pbb_share_get(p_username text, p_device text, p_token text, p_share uuid)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  s pbb.app_share;
  o pbb.users;
begin
  select * into s from pbb.app_share where id = p_share;
  if found then
    select * into o from pbb.users where id = s.owner_id;
  end if;
  if not found or o.disabled or (s.owner_id <> uid
     and not exists (select 1 from pbb.app_share_to t where t.share_id = s.id and t.user_id = uid)) then
    perform pbb.log(p_username, p_device, 'share_get', false, 'not_found');
    return json_build_object('ok', false, 'code', 'not_found', 'error', 'compartilhamento não encontrado / share not found');
  end if;
  update pbb.app_share_to set fetched_version = s.version, fetched_at = now() where share_id = s.id and user_id = uid;
  perform pbb.log(p_username, p_device, 'share_get', true, s.id::text);
  return json_build_object('ok', true, 'id', s.id, 'owner', o.username, 'owner_display', o.display_name,
    'title', s.title, 'description', s.description, 'notebook', s.notebook, 'body', s.body, 'sha256', s.sha256,
    'bytes', s.bytes, 'version', s.version, 'updated_at', s.updated_at);
end $$;

-- The owner withdraws a share (p_recipients null) or removes some recipients; a recipient removes it from their own
-- inbox (only themselves, whatever p_recipients says).
create or replace function public.pbb_share_revoke(p_username text, p_device text, p_token text, p_share uuid,
  p_recipients json default null)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  r record;
begin
  if exists (select 1 from pbb.app_share s where s.id = p_share and s.owner_id = uid) then
    if p_recipients is null then
      delete from pbb.app_share where id = p_share;
      perform pbb.log(p_username, p_device, 'share_delete', true, p_share::text);
      return json_build_object('ok', true, 'deleted', true);
    end if;
    select * into r from pbb.share_recipients(uid, p_recipients);
    delete from pbb.app_share_to t where t.share_id = p_share and t.user_id = any (r.ids);
    perform pbb.log(p_username, p_device, 'share_revoke', true, p_share::text);
    return json_build_object('ok', true, 'deleted', false, 'recipients', pbb.share_recipients_json(p_share));
  end if;
  delete from pbb.app_share_to t where t.share_id = p_share and t.user_id = uid;
  if not found then
    return json_build_object('ok', false, 'code', 'not_found', 'error', 'compartilhamento não encontrado / share not found');
  end if;
  perform pbb.log(p_username, p_device, 'share_leave', true, p_share::text);
  return json_build_object('ok', true, 'deleted', false, 'left', true);
end $$;

-- ---------------------------------------------------------------- permissions

revoke all on all functions in schema pbb from public, anon, authenticated;
revoke all on function public.pbb_share_put(text, text, text, uuid, text, text, text, text, text, bigint, json),
  public.pbb_share_list(text, text, text), public.pbb_share_get(text, text, text, uuid),
  public.pbb_share_revoke(text, text, text, uuid, json) from public, authenticated;
grant execute on function public.pbb_share_put(text, text, text, uuid, text, text, text, text, text, bigint, json),
  public.pbb_share_list(text, text, text), public.pbb_share_get(text, text, text, uuid),
  public.pbb_share_revoke(text, text, text, uuid, json) to anon;
