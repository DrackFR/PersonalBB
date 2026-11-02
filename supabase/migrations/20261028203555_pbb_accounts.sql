-- PersonalBB accounts: users with a personal key (XXXX-XXXX-XXXX-XXXX-XXXXXXXXXXX), devices with session
-- tokens, and an auth log. Tables live in the private schema pbb (not exposed by the API); the app only calls
-- the SECURITY DEFINER functions public.pbb_* below with the publishable key. Keys are bcrypt hashes and
-- session tokens SHA-256 hashes: no secret is stored in clear.
create extension if not exists pgcrypto with schema extensions;

create schema if not exists pbb;
revoke all on schema pbb from public, anon, authenticated;

create table pbb.users (
  id uuid primary key default gen_random_uuid(),
  username text not null check (username ~ '^[A-Za-z0-9._-]{3,32}$'),
  display_name text,
  role text not null default 'user' check (role in ('admin', 'user')),
  key_hash text not null,
  key_hint text not null,
  max_devices int not null default 3 check (max_devices between 1 and 20),
  disabled boolean not null default false,
  note text,
  created_at timestamptz not null default now(),
  created_by uuid references pbb.users (id),
  key_rotated_at timestamptz not null default now()
);
create unique index users_username_ci on pbb.users (lower(username));

create table pbb.devices (
  user_id uuid not null references pbb.users (id) on delete cascade,
  device_hash text not null check (device_hash ~ '^[0-9a-f]{64}$'),
  label text,
  token_hash text,
  token_issued_at timestamptz,
  first_seen timestamptz not null default now(),
  last_seen timestamptz not null default now(),
  revoked boolean not null default false,
  primary key (user_id, device_hash)
);

create table pbb.auth_events (
  id bigserial primary key,
  at timestamptz not null default now(),
  username text,
  device_hash text,
  action text not null,
  ok boolean not null,
  reason text
);
create index auth_events_user_at on pbb.auth_events (lower(username), at desc);

alter table pbb.users enable row level security;
alter table pbb.devices enable row level security;
alter table pbb.auth_events enable row level security;

-- ---------------------------------------------------------------- helpers (not callable through the API)

create or replace function pbb.new_key() returns text
language plpgsql volatile set search_path = '' as $$
declare
  alphabet constant text := '0123456789ABCDEFGHJKMNPQRSTVWXYZ';  -- Crockford base32: no I, L, O, U
  b bytea := extensions.gen_random_bytes(27);
  s text := '';
  i int;
begin
  for i in 0..26 loop
    s := s || substr(alphabet, (get_byte(b, i) % 32) + 1, 1);  -- 256 is a multiple of 32: uniform
  end loop;
  return substr(s, 1, 4) || '-' || substr(s, 5, 4) || '-' || substr(s, 9, 4) || '-' || substr(s, 13, 4) || '-' || substr(s, 17, 11);
end $$;

create or replace function pbb.norm_key(k text) returns text
language sql immutable set search_path = '' as $$
  select upper(regexp_replace(coalesce(k, ''), '\s', '', 'g'))
$$;

create or replace function pbb.sha256(t text) returns text
language sql immutable set search_path = '' as $$
  select encode(extensions.digest(t, 'sha256'), 'hex')
$$;

create or replace function pbb.log(p_user text, p_device text, p_action text, p_ok boolean, p_reason text) returns void
language sql volatile set search_path = '' as $$
  insert into pbb.auth_events (username, device_hash, action, ok, reason) values (p_user, p_device, p_action, p_ok, p_reason)
$$;

-- Session check shared by the user and admin functions: returns the user row id or raises.
create or replace function pbb.session_user_id(p_username text, p_device text, p_token text) returns uuid
language plpgsql volatile set search_path = '' as $$
declare
  u pbb.users;
  d pbb.devices;
begin
  select * into u from pbb.users where lower(username) = lower(p_username);
  if not found or u.disabled then
    raise exception 'sessao invalida' using errcode = '28000';
  end if;
  select * into d from pbb.devices where user_id = u.id and device_hash = p_device;
  if not found or d.revoked or d.token_hash is null or d.token_hash <> pbb.sha256(coalesce(p_token, ''))
     or d.token_issued_at < u.key_rotated_at then
    raise exception 'sessao invalida' using errcode = '28000';
  end if;
  update pbb.devices set last_seen = now() where user_id = u.id and device_hash = p_device;
  return u.id;
end $$;

create or replace function pbb.admin_id(p_username text, p_device text, p_token text) returns uuid
language plpgsql volatile set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  if not exists (select 1 from pbb.users where id = uid and role = 'admin') then
    raise exception 'somente administradores' using errcode = '42501';
  end if;
  return uid;
end $$;

-- ---------------------------------------------------------------- API (publishable key)

-- First run only: creates the administrator while there are no users; returns the key once.
create or replace function public.pbb_bootstrap_admin(p_username text, p_display text default null) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  k text;
begin
  lock table pbb.users in exclusive mode;
  if exists (select 1 from pbb.users) then
    raise exception 'ja existe um administrador' using errcode = '42501';
  end if;
  k := pbb.new_key();
  insert into pbb.users (username, display_name, role, key_hash, key_hint)
  values (p_username, p_display, 'admin', extensions.crypt(pbb.norm_key(k), extensions.gen_salt('bf', 10)), right(k, 4));
  perform pbb.log(p_username, null, 'bootstrap', true, null);
  return json_build_object('username', p_username, 'key', k, 'role', 'admin');
end $$;

create or replace function public.pbb_status() returns json
language sql stable security definer set search_path = '' as $$
  select json_build_object('has_users', exists (select 1 from pbb.users), 'server_time', now())
$$;

-- Sign in on a device: checks the key, registers the device (within max_devices) and returns a session token.
create or replace function public.pbb_activate(p_username text, p_key text, p_device text, p_label text default null) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  u pbb.users;
  fails int;
  active int;
  tok text;
begin
  if p_device !~ '^[0-9a-f]{64}$' then
    raise exception 'dispositivo invalido' using errcode = '22023';
  end if;
  select count(*) into fails from pbb.auth_events
   where lower(username) = lower(p_username) and action = 'activate' and not ok and at > now() - interval '15 minutes';
  if fails >= 8 then
    perform pbb.log(p_username, p_device, 'activate', false, 'bloqueado');
    raise exception 'muitas tentativas; tente de novo em 15 minutos' using errcode = '42501';
  end if;
  select * into u from pbb.users where lower(username) = lower(p_username);
  if not found or u.key_hash <> extensions.crypt(pbb.norm_key(p_key), u.key_hash) then
    perform pbb.log(p_username, p_device, 'activate', false, 'credenciais');
    raise exception 'usuario ou chave invalidos' using errcode = '28000';
  end if;
  if u.disabled then
    perform pbb.log(p_username, p_device, 'activate', false, 'desativado');
    raise exception 'usuario desativado' using errcode = '42501';
  end if;
  if not exists (select 1 from pbb.devices where user_id = u.id and device_hash = p_device and not revoked) then
    select count(*) into active from pbb.devices where user_id = u.id and not revoked;
    if active >= u.max_devices then
      perform pbb.log(p_username, p_device, 'activate', false, 'limite de dispositivos');
      raise exception 'limite de % dispositivos atingido; peca ao administrador para liberar um', u.max_devices using errcode = '42501';
    end if;
  end if;
  tok := encode(extensions.gen_random_bytes(32), 'hex');
  insert into pbb.devices (user_id, device_hash, label, token_hash, token_issued_at)
  values (u.id, p_device, left(p_label, 80), pbb.sha256(tok), now())
  on conflict (user_id, device_hash) do update
    set token_hash = excluded.token_hash, token_issued_at = now(), last_seen = now(), revoked = false,
        label = coalesce(excluded.label, pbb.devices.label);
  perform pbb.log(u.username, p_device, 'activate', true, null);
  return json_build_object('username', u.username, 'display_name', u.display_name, 'role', u.role, 'token', tok);
end $$;

-- Start-up check with the stored session token (no key needed).
create or replace function public.pbb_check(p_username text, p_device text, p_token text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  u pbb.users;
begin
  select * into u from pbb.users where id = uid;
  return json_build_object('username', u.username, 'display_name', u.display_name, 'role', u.role, 'ok', true);
end $$;

-- Log off: ends the session on this device and frees its slot.
create or replace function public.pbb_logout(p_username text, p_device text, p_token text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  update pbb.devices set token_hash = null, revoked = true where user_id = uid and device_hash = p_device;
  perform pbb.log(p_username, p_device, 'logout', true, null);
  return json_build_object('ok', true);
end $$;

-- ---------------------------------------------------------------- admin (an administrator's own session)

create or replace function public.pbb_admin_create_user(p_admin text, p_device text, p_token text, p_username text,
  p_display text default null, p_role text default 'user', p_max_devices int default 3, p_note text default null) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  aid uuid := pbb.admin_id(p_admin, p_device, p_token);
  k text := pbb.new_key();
begin
  insert into pbb.users (username, display_name, role, key_hash, key_hint, max_devices, note, created_by)
  values (p_username, p_display, coalesce(p_role, 'user'), extensions.crypt(pbb.norm_key(k), extensions.gen_salt('bf', 10)),
          right(k, 4), coalesce(p_max_devices, 3), p_note, aid);
  perform pbb.log(p_username, null, 'create', true, 'por ' || p_admin);
  return json_build_object('username', p_username, 'key', k);
exception when unique_violation then
  raise exception 'usuario % ja existe', p_username using errcode = '23505';
end $$;

create or replace function public.pbb_admin_list_users(p_admin text, p_device text, p_token text) returns json
language plpgsql volatile security definer set search_path = '' as $$
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  return coalesce((
    select json_agg(json_build_object(
      'username', u.username, 'display_name', u.display_name, 'role', u.role, 'disabled', u.disabled,
      'max_devices', u.max_devices, 'key_hint', u.key_hint, 'note', u.note, 'created_at', u.created_at,
      'devices', (select coalesce(json_agg(json_build_object('device', left(d.device_hash, 12), 'label', d.label,
                         'last_seen', d.last_seen, 'revoked', d.revoked) order by d.last_seen desc), '[]'::json)
                  from pbb.devices d where d.user_id = u.id))
      order by u.created_at)
    from pbb.users u), '[]'::json);
end $$;

create or replace function public.pbb_admin_set_disabled(p_admin text, p_device text, p_token text, p_username text, p_disabled boolean) returns json
language plpgsql volatile security definer set search_path = '' as $$
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  if lower(p_username) = lower(p_admin) then
    raise exception 'nao desative a propria conta' using errcode = '42501';
  end if;
  update pbb.users set disabled = p_disabled where lower(username) = lower(p_username);
  perform pbb.log(p_username, null, case when p_disabled then 'disable' else 'enable' end, true, 'por ' || p_admin);
  return json_build_object('ok', found);
end $$;

-- New key for a user (shown once); every existing session of that user stops working.
create or replace function public.pbb_admin_reset_key(p_admin text, p_device text, p_token text, p_username text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  k text := pbb.new_key();
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  update pbb.users set key_hash = extensions.crypt(pbb.norm_key(k), extensions.gen_salt('bf', 10)), key_hint = right(k, 4),
                       key_rotated_at = now()
   where lower(username) = lower(p_username);
  if not found then
    raise exception 'usuario % nao existe', p_username using errcode = '22023';
  end if;
  perform pbb.log(p_username, null, 'reset_key', true, 'por ' || p_admin);
  return json_build_object('username', p_username, 'key', k);
end $$;

create or replace function public.pbb_admin_revoke_device(p_admin text, p_device text, p_token text, p_username text, p_device_prefix text) returns json
language plpgsql volatile security definer set search_path = '' as $$
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  update pbb.devices d set revoked = true, token_hash = null
    from pbb.users u
   where u.id = d.user_id and lower(u.username) = lower(p_username) and d.device_hash like p_device_prefix || '%'
     and length(p_device_prefix) >= 8;
  perform pbb.log(p_username, p_device_prefix, 'revoke_device', true, 'por ' || p_admin);
  return json_build_object('ok', found);
end $$;

-- Only the pbb_* entry points are callable; helpers and tables stay private.
revoke all on all functions in schema pbb from public, anon, authenticated;
revoke all on function public.pbb_bootstrap_admin(text, text), public.pbb_status(), public.pbb_activate(text, text, text, text),
  public.pbb_check(text, text, text), public.pbb_logout(text, text, text),
  public.pbb_admin_create_user(text, text, text, text, text, text, int, text), public.pbb_admin_list_users(text, text, text),
  public.pbb_admin_set_disabled(text, text, text, text, boolean), public.pbb_admin_reset_key(text, text, text, text),
  public.pbb_admin_revoke_device(text, text, text, text, text) from public;
grant execute on function public.pbb_bootstrap_admin(text, text), public.pbb_status(), public.pbb_activate(text, text, text, text),
  public.pbb_check(text, text, text), public.pbb_logout(text, text, text),
  public.pbb_admin_create_user(text, text, text, text, text, text, int, text), public.pbb_admin_list_users(text, text, text),
  public.pbb_admin_set_disabled(text, text, text, text, boolean), public.pbb_admin_reset_key(text, text, text, text),
  public.pbb_admin_revoke_device(text, text, text, text, text) to anon, authenticated;
