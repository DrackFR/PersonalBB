-- Contas v2 (docs/auth-v2.md): sign-in with a password the user chooses, activation keys that grant N-day licenses,
-- encrypted settings sync and the published app version. Existing accounts keep working unchanged: they stay
-- pw_kind 'key' (the personal key is still their secret), have no expiry and keep their sessions and their vault.
-- Every public.pbb_* function keeps its signature; refusals that must stay logged return {ok:false, error, code}.

-- ---------------------------------------------------------------- tables

create table pbb.activation_keys (
  id bigint generated always as identity primary key,
  key_hash text not null unique check (key_hash ~ '^[0-9a-f]{64}$'),
  key_hint text not null,
  days int not null check (days between 1 and 3650),
  note text check (length(note) <= 200),
  created_by uuid references pbb.users (id),
  created_at timestamptz not null default now(),
  valid_until timestamptz,
  redeemed_by uuid references pbb.users (id),
  redeemed_at timestamptz,
  revoked_at timestamptz,
  purpose text not null default 'any' check (purpose in ('signup', 'renewal', 'any')),
  check ((redeemed_by is null) = (redeemed_at is null))
);

-- Defaults keep today's behaviour for the existing rows: personal key, no expiry, no forced change.
alter table pbb.users
  add column pw_kind text not null default 'key' check (pw_kind in ('key', 'password')),
  add column must_change_password boolean not null default false,
  add column license_expires_at timestamptz,
  add column activation_key_id bigint references pbb.activation_keys (id),
  add column password_changed_at timestamptz;

-- One row per redeemed key; the unique key_id is a second guard against redeeming a key twice.
create table pbb.redemptions (
  id bigint generated always as identity primary key,
  key_id bigint not null unique references pbb.activation_keys (id),
  user_id uuid not null references pbb.users (id),
  at timestamptz not null default now(),
  days int not null,
  expires_before timestamptz,
  expires_after timestamptz,
  kind text not null check (kind in ('signup', 'renewal'))
);
create index redemptions_user_at on pbb.redemptions (user_id, at desc);

-- Preferences synced between computers, encrypted by the worker with the vault key (the server sees ciphertext only).
create table pbb.user_settings (
  user_id uuid not null references pbb.users (id) on delete cascade,
  name text not null check (name ~ '^[a-z][a-z0-9._-]{1,63}$'),
  blob text not null check (length(blob) between 16 and 262144),
  updated_at timestamptz not null default now(),
  updated_device text,
  primary key (user_id, name)
);

create table pbb.app_release (
  id int primary key default 1 check (id = 1),
  version text not null check (length(version) <= 32 and version ~ '^[0-9]+(\.[0-9]+){1,3}([-+][0-9A-Za-z.-]+)?$'),
  url text check (url ~ '^https://'),
  notes text check (length(notes) <= 4000),
  published_at timestamptz not null default now()
);

create index auth_events_device_at on pbb.auth_events (device_hash, at desc);

alter table pbb.activation_keys enable row level security;
alter table pbb.redemptions enable row level security;
alter table pbb.user_settings enable row level security;
alter table pbb.app_release enable row level security;

-- ---------------------------------------------------------------- helpers (not callable through the API)

-- Activation key PBB-XXXXX-XXXXX-XXXXX-XXXXX: 20 Crockford base32 characters (100 bits).
create or replace function pbb.new_activation_key() returns text
language plpgsql volatile set search_path = '' as $$
declare
  alphabet constant text := '0123456789ABCDEFGHJKMNPQRSTVWXYZ';
  b bytea := extensions.gen_random_bytes(20);
  s text := '';
begin
  for i in 0..19 loop
    s := s || substr(alphabet, (get_byte(b, i) % 32) + 1, 1);  -- 256 is a multiple of 32: uniform
  end loop;
  return 'PBB-' || substr(s, 1, 5) || '-' || substr(s, 6, 5) || '-' || substr(s, 11, 5) || '-' || substr(s, 16, 5);
end $$;

-- Uppercase, Crockford look-alikes (O->0, I/L->1), only [A-Z0-9]. The PBB prefix is dropped only when it is extra
-- (23 characters), because a key may itself start with PBB.
create or replace function pbb.norm_activation_key(k text) returns text
language sql immutable set search_path = '' as $$
  select case when length(s) = 23 and left(s, 3) = 'PBB' then substr(s, 4) else s end
    from (select regexp_replace(translate(upper(coalesce(k, '')), 'OIL', '011'), '[^A-Z0-9]', '', 'g') as s) n
$$;

create or replace function pbb.activation_key_hash(k text) returns text
language sql immutable set search_path = '' as $$
  select pbb.sha256(pbb.norm_activation_key(k))
$$;

-- What bcrypt sees: a personal key (or temporary password) is normalised like before; a password is taken as typed.
create or replace function pbb.secret_probe(p_kind text, p_secret text) returns text
language sql immutable set search_path = '' as $$
  select case when p_kind = 'password' then coalesce(p_secret, '') else pbb.norm_key(p_secret) end
$$;

-- Every check costs exactly one cost-12 bcrypt plus, while any pre-v2 (cost-10) hash is left, one cost-10 bcrypt, so
-- timing tells neither whether a username exists nor whether its account predates v2. A pre-v2 hash is only re-hashed
-- at a successful sign-in, which a client kept signed in by pbb_check may never do.
create or replace function pbb.secret_ok(u pbb.users, p_secret text) returns boolean
language plpgsql volatile set search_path = '' as $$
declare
  probe text := case when u.id is null then coalesce(p_secret, '') else pbb.secret_probe(u.pw_kind, p_secret) end;
  pre_v2 boolean := u.id is not null and left(u.key_hash, 7) <> '$2a$12$';
  ok boolean := false;
begin
  if u.id is null or pre_v2 then
    perform extensions.crypt(probe, extensions.gen_salt('bf', 12));
  end if;
  if u.id is not null then
    ok := u.key_hash = extensions.crypt(probe, u.key_hash);
  end if;
  if not pre_v2 and exists (select 1 from pbb.users x where left(x.key_hash, 7) <> '$2a$12$') then
    perform extensions.crypt(probe, extensions.gen_salt('bf', 10));
  end if;
  return ok;
end $$;

-- Null when the password is acceptable, else the reason (pt-BR).
create or replace function pbb.password_problem(p_username text, p_password text) returns text
language sql immutable set search_path = '' as $$
  select case
    when octet_length(coalesce(p_password, '')) not between 10 and 72
      then 'a senha deve ter de 10 a 72 caracteres (letras acentuadas contam como 2)'
    when lower(p_password) = lower(p_username) then 'a senha não pode ser igual ao nome de usuário'
    when p_password ~ '^(.)\1*$' then 'a senha não pode ser um único caractere repetido'
  end
$$;

create or replace function pbb.license_ok(p_expires timestamptz) returns boolean
language sql stable set search_path = '' as $$
  select p_expires is null or p_expires > now()
$$;

create or replace function pbb.days_left(p_expires timestamptz) returns int
language sql stable strict set search_path = '' as $$
  select greatest(0, ceil(extract(epoch from p_expires - now()) / 86400))::int
$$;

-- 8 failures in 15 minutes lock a username (sign-in, renewal, password change) or a computer (signup, renewal).
create or replace function pbb.locked(p_username text, p_device text) returns boolean
language sql stable set search_path = '' as $$
  select (p_username is not null and (select count(*) from pbb.auth_events
            where lower(username) = lower(p_username) and not ok
              and action in ('activate', 'login', 'redeem', 'change_password')
              and at > now() - interval '15 minutes') >= 8)
      or (p_device is not null and (select count(*) from pbb.auth_events
            where device_hash = p_device and not ok and action in ('signup', 'redeem')
              and at > now() - interval '15 minutes') >= 8)
$$;

create or replace function pbb.refusal(p_code text, p_error text default null) returns json
language sql immutable set search_path = '' as $$
  select json_build_object('ok', false, 'code', p_code, 'error', coalesce(p_error, case p_code
    when 'bad_credentials' then 'usuário ou senha inválidos'
    when 'locked' then 'muitas tentativas; tente de novo em 15 minutos'
    when 'disabled' then 'usuário desativado'
    when 'license_expired' then 'licença vencida: informe uma nova chave de ativação para renovar'
    when 'invalid_key' then 'chave de ativação inválida'
    when 'key_used' then 'esta chave de ativação já foi usada'
    when 'key_revoked' then 'esta chave de ativação foi revogada'
    when 'key_expired' then 'o prazo para usar esta chave de ativação terminou'
    when 'username_taken' then 'este nome de usuário já existe'
    when 'invalid_username' then 'usuário: de 3 a 32 caracteres (letras, números, ponto, _ ou -)'
    when 'lifetime' then 'esta conta não tem vencimento; não é preciso renovar'
    when 'invalid_device' then 'dispositivo inválido'
    else p_code end))
$$;

-- A refusal that is recorded (it counts towards the lockout); callers return it instead of raising so it commits.
create or replace function pbb.deny(p_user text, p_device text, p_action text, p_code text, p_error text default null)
returns json language plpgsql volatile set search_path = '' as $$
begin
  perform pbb.log(p_user, p_device, p_action, false, p_code);
  return pbb.refusal(p_code, p_error);
end $$;

-- Why an activation key cannot be used for p_use ('signup' or 'renewal'); code is null when it can.
create or replace function pbb.key_refusal(k pbb.activation_keys, p_use text, out code text, out error text)
language plpgsql stable set search_path = '' as $$
begin
  if k.id is null then
    code := 'invalid_key';
  elsif k.redeemed_at is not null then
    code := 'key_used';
  elsif k.revoked_at is not null then
    code := 'key_revoked';
  elsif k.valid_until <= now() then
    code := 'key_expired';
  elsif k.purpose not in ('any', p_use) then
    code := 'invalid_key';
    error := case p_use when 'signup' then 'esta chave serve só para renovar uma licença'
                        else 'esta chave serve só para criar uma conta' end;
  end if;
end $$;

create or replace function pbb.account_json(u pbb.users) returns jsonb
language sql stable set search_path = '' as $$
  select jsonb_build_object('ok', true, 'username', u.username, 'display_name', u.display_name, 'role', u.role,
    'pw_kind', u.pw_kind, 'must_change_password', u.must_change_password,
    'license_expires_at', u.license_expires_at, 'days_left', pbb.days_left(u.license_expires_at))
$$;

create or replace function pbb.device_slot_free(u pbb.users, p_device text) returns boolean
language sql stable set search_path = '' as $$
  select exists (select 1 from pbb.devices where user_id = u.id and device_hash = p_device and not revoked)
      or (select count(*) from pbb.devices where user_id = u.id and not revoked) < u.max_devices
$$;

-- New session token for this device (stored only as SHA-256); returns the token in clear once.
create or replace function pbb.issue_token(p_user uuid, p_device text, p_label text) returns text
language plpgsql volatile set search_path = '' as $$
declare
  tok text := encode(extensions.gen_random_bytes(32), 'hex');
begin
  insert into pbb.devices (user_id, device_hash, label, token_hash, token_issued_at)
  values (p_user, p_device, left(p_label, 80), pbb.sha256(tok), now())
  on conflict (user_id, device_hash) do update
    set token_hash = excluded.token_hash, token_issued_at = now(), last_seen = now(), revoked = false,
        label = coalesce(excluded.label, pbb.devices.label);
  return tok;
end $$;

-- Sign-in shared by pbb_activate (old clients) and pbb_login.
create or replace function pbb.sign_in(p_action text, p_username text, p_secret text, p_device text, p_label text)
returns json language plpgsql volatile set search_path = '' as $$
declare
  u pbb.users;
begin
  if coalesce(p_device, '') !~ '^[0-9a-f]{64}$' then
    return pbb.refusal('invalid_device');
  end if;
  if pbb.locked(p_username, null) then
    return pbb.deny(p_username, p_device, p_action, 'locked');
  end if;
  select * into u from pbb.users where lower(username) = lower(p_username);
  if not pbb.secret_ok(u, p_secret) then
    return pbb.deny(p_username, p_device, p_action, 'bad_credentials',
                    case when p_action = 'activate' then 'usuário ou chave inválidos' end);
  end if;
  if u.disabled then
    return pbb.deny(u.username, p_device, p_action, 'disabled');
  end if;
  if not pbb.license_ok(u.license_expires_at) then
    return (pbb.deny(u.username, p_device, p_action, 'license_expired')::jsonb
            || jsonb_build_object('license_expires_at', u.license_expires_at))::json;
  end if;
  if not pbb.device_slot_free(u, p_device) then
    return pbb.deny(u.username, p_device, p_action, 'device_limit',
                    format('limite de %s dispositivos atingido; peça ao administrador para liberar um', u.max_devices));
  end if;
  if left(u.key_hash, 7) <> '$2a$12$' then
    -- Pre-v2 hashes are bcrypt cost 10: re-hash at cost 12, which also ends secret_ok's cost-10 padding once none is left.
    update pbb.users set key_hash = extensions.crypt(pbb.secret_probe(u.pw_kind, p_secret), extensions.gen_salt('bf', 12))
     where id = u.id;
  end if;
  perform pbb.log(u.username, p_device, p_action, true, null);
  return (pbb.account_json(u) || jsonb_build_object('token', pbb.issue_token(u.id, p_device, p_label)))::json;
end $$;

-- New random personal key (shown once) as a temporary password: must be changed at the next sign-in, and every
-- session of the user ends.
create or replace function pbb.reset_secret(p_user uuid) returns text
language plpgsql volatile set search_path = '' as $$
declare
  k text := pbb.new_key();
begin
  update pbb.users set key_hash = extensions.crypt(pbb.norm_key(k), extensions.gen_salt('bf', 12)), key_hint = right(k, 4),
                       pw_kind = 'key', must_change_password = true, key_rotated_at = now()
   where id = p_user;
  update pbb.devices set token_hash = null where user_id = p_user;
  return k;
end $$;

-- Swap the vault for one encrypted with the new password's key, in the same transaction as the password change.
-- p_vault: {"check", "items": [{"name", "blob"}], "settings"?: [{"name", "blob"}]}; without "settings" the synced
-- preferences are left as they are.
create or replace function pbb.replace_vault(p_user uuid, p_device text, p_vault json) returns void
language plpgsql volatile set search_path = '' as $$
begin
  if json_typeof(p_vault -> 'items') is distinct from 'array' or json_array_length(p_vault -> 'items') > 64
     or json_typeof(p_vault -> 'settings') not in ('array', 'null')
     or (json_typeof(p_vault -> 'settings') = 'array' and json_array_length(p_vault -> 'settings') > 128) then
    raise exception 'cofre inválido' using errcode = '22023';
  end if;
  delete from pbb.vault where user_id = p_user;
  delete from pbb.vault_meta where user_id = p_user;
  insert into pbb.vault_meta (user_id, check_tag) values (p_user, p_vault ->> 'check');
  insert into pbb.vault (user_id, name, blob, updated_device)
  select p_user, it ->> 'name', it ->> 'blob', left(p_device, 12) from json_array_elements(p_vault -> 'items') it;
  if json_typeof(p_vault -> 'settings') = 'array' then
    delete from pbb.user_settings where user_id = p_user;
    insert into pbb.user_settings (user_id, name, blob, updated_device)
    select p_user, it ->> 'name', it ->> 'blob', left(p_device, 12) from json_array_elements(p_vault -> 'settings') it;
  end if;
end $$;

-- Session check: also refuses a session idle for more than 60 days and an expired license. The reason goes in the
-- error detail, and only to a caller that holds the right token.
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
  if d.last_seen < now() - interval '60 days' then
    raise exception 'sessao invalida' using errcode = '28000', detail = 'idle';
  end if;
  if not pbb.license_ok(u.license_expires_at) then
    raise exception 'sessao invalida' using errcode = '28000', detail = 'license_expired';
  end if;
  update pbb.devices set last_seen = now() where user_id = u.id and device_hash = p_device;
  return u.id;
end $$;

-- ---------------------------------------------------------------- API kept (same signatures)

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
  insert into pbb.users (username, display_name, role, key_hash, key_hint, pw_kind, must_change_password)
  values (p_username, p_display, 'admin', extensions.crypt(pbb.norm_key(k), extensions.gen_salt('bf', 12)), right(k, 4),
          'key', false);
  perform pbb.log(p_username, null, 'bootstrap', true, null);
  return json_build_object('username', p_username, 'key', k, 'role', 'admin');
end $$;

create or replace function public.pbb_status() returns json
language sql stable security definer set search_path = '' as $$
  select json_build_object('has_users', exists (select 1 from pbb.users), 'server_time', now(), 'signup', true)
$$;

-- Old clients sign in here with the personal key; it now checks by pw_kind and refuses an expired license.
create or replace function public.pbb_activate(p_username text, p_key text, p_device text, p_label text default null) returns json
language plpgsql volatile security definer set search_path = '' as $$
begin
  return pbb.sign_in('activate', p_username, p_key, p_device, p_label);
end $$;

create or replace function public.pbb_check(p_username text, p_device text, p_token text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  u pbb.users;
begin
  select * into u from pbb.users where id = uid;
  return pbb.account_json(u)::json;
end $$;

create or replace function public.pbb_admin_create_user(p_admin text, p_device text, p_token text, p_username text,
  p_display text default null, p_role text default 'user', p_max_devices int default 3, p_note text default null) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  aid uuid := pbb.admin_id(p_admin, p_device, p_token);
  k text := pbb.new_key();
begin
  insert into pbb.users (username, display_name, role, key_hash, key_hint, max_devices, note, created_by, pw_kind,
                         must_change_password)
  values (p_username, p_display, coalesce(p_role, 'user'), extensions.crypt(pbb.norm_key(k), extensions.gen_salt('bf', 12)),
          right(k, 4), coalesce(p_max_devices, 3), p_note, aid, 'key', true);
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
      'pw_kind', u.pw_kind, 'must_change_password', u.must_change_password,
      'license_expires_at', u.license_expires_at, 'days_left', pbb.days_left(u.license_expires_at),
      'activation_key_hint', (select k.key_hint from pbb.activation_keys k where k.id = u.activation_key_id),
      'last_login', (select max(e.at) from pbb.auth_events e
                      where lower(e.username) = lower(u.username) and e.ok and e.action in ('activate', 'login', 'signup')),
      'devices', (select coalesce(json_agg(json_build_object('device', left(d.device_hash, 12), 'label', d.label,
                         'last_seen', d.last_seen, 'revoked', d.revoked) order by d.last_seen desc), '[]'::json)
                  from pbb.devices d where d.user_id = u.id))
      order by u.created_at)
    from pbb.users u), '[]'::json);
end $$;

create or replace function public.pbb_admin_reset_key(p_admin text, p_device text, p_token text, p_username text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid;
  k text;
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  select id into uid from pbb.users where lower(username) = lower(p_username);
  if uid is null then
    raise exception 'usuario % nao existe', p_username using errcode = '22023';
  end if;
  k := pbb.reset_secret(uid);
  perform pbb.log(p_username, null, 'reset_key', true, 'por ' || p_admin);
  return json_build_object('username', p_username, 'key', k);
end $$;

create or replace function public.pbb_recover_key(p_username text, p_code text)
returns json language plpgsql security definer set search_path to '' as $$
declare
  u pbb.users;
  r pbb.recovery;
  k text;
begin
  select * into u from pbb.users where lower(username) = lower(p_username);
  if found then
    select * into r from pbb.recovery
     where user_id = u.id and used_at is null and expires_at > now() and code_hash = pbb.sha256(coalesce(p_code, ''))
     order by id desc limit 1;
  end if;
  if u.id is null or r.id is null then
    perform pbb.log(p_username, null, 'recover', false, 'codigo invalido');
    raise exception 'codigo de recuperacao invalido ou expirado' using errcode = '28000';
  end if;
  update pbb.recovery set used_at = now() where id = r.id;
  update pbb.users set disabled = false where id = u.id;
  k := pbb.reset_secret(u.id);
  perform pbb.log(u.username, null, 'recover', true, null);
  return json_build_object('username', u.username, 'key', k);
end $$;

-- ---------------------------------------------------------------- API new: the user's own account

create or replace function public.pbb_login(p_username text, p_password text, p_device text, p_label text default null)
returns json language plpgsql volatile security definer set search_path = '' as $$
begin
  return pbb.sign_in('login', p_username, p_password, p_device, p_label);
end $$;

create or replace function public.pbb_signup(p_username text, p_password text, p_activation_key text, p_device text,
  p_label text default null, p_display text default null) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  k pbb.activation_keys;
  why record;
  u pbb.users;
  problem text := pbb.password_problem(p_username, p_password);
begin
  if coalesce(p_device, '') !~ '^[0-9a-f]{64}$' then
    return pbb.refusal('invalid_device');
  end if;
  if pbb.locked(null, p_device) then
    return pbb.deny(p_username, p_device, 'signup', 'locked');
  end if;
  if coalesce(p_username, '') !~ '^[A-Za-z0-9._-]{3,32}$' then
    return pbb.refusal('invalid_username');
  end if;
  if problem is not null then
    return pbb.refusal('weak_password', problem);
  end if;
  -- The row lock makes a concurrent signup with the same key wait here, then find the key already used.
  select * into k from pbb.activation_keys where key_hash = pbb.activation_key_hash(p_activation_key) for update;
  select * into why from pbb.key_refusal(k, 'signup');
  if why.code is not null then
    return pbb.deny(p_username, p_device, 'signup', why.code, why.error);
  end if;
  begin
    insert into pbb.users (username, display_name, key_hash, key_hint, pw_kind, license_expires_at, activation_key_id,
                           password_changed_at)
    values (p_username, left(nullif(btrim(p_display), ''), 80), extensions.crypt(p_password, extensions.gen_salt('bf', 12)),
            '', 'password', now() + make_interval(days => k.days), k.id, now())
    returning * into u;
  exception when unique_violation then
    return pbb.deny(p_username, p_device, 'signup', 'username_taken');
  end;
  update pbb.activation_keys set redeemed_by = u.id, redeemed_at = now() where id = k.id;
  insert into pbb.redemptions (key_id, user_id, days, expires_before, expires_after, kind)
  values (k.id, u.id, k.days, null, u.license_expires_at, 'signup');
  perform pbb.log(u.username, p_device, 'signup', true, 'chave ' || k.key_hint);
  return (pbb.account_json(u) || jsonb_build_object('token', pbb.issue_token(u.id, p_device, p_label)))::json;
end $$;

-- Renewal: adds the key's days to max(now, current expiry). Works with an expired license (no session needed).
create or replace function public.pbb_redeem_key(p_username text, p_password text, p_activation_key text, p_device text)
returns json language plpgsql volatile security definer set search_path = '' as $$
declare
  u pbb.users;
  k pbb.activation_keys;
  why record;
  old_expiry timestamptz;
begin
  if coalesce(p_device, '') !~ '^[0-9a-f]{64}$' then
    return pbb.refusal('invalid_device');
  end if;
  if pbb.locked(p_username, p_device) then
    return pbb.deny(p_username, p_device, 'redeem', 'locked');
  end if;
  select * into u from pbb.users where lower(username) = lower(p_username) for update;
  if not pbb.secret_ok(u, p_password) then
    return pbb.deny(p_username, p_device, 'redeem', 'bad_credentials');
  end if;
  if u.disabled then
    return pbb.deny(u.username, p_device, 'redeem', 'disabled');
  end if;
  if u.license_expires_at is null then
    return pbb.deny(u.username, p_device, 'redeem', 'lifetime');
  end if;
  select * into k from pbb.activation_keys where key_hash = pbb.activation_key_hash(p_activation_key) for update;
  select * into why from pbb.key_refusal(k, 'renewal');
  if why.code is not null then
    return pbb.deny(u.username, p_device, 'redeem', why.code, why.error);
  end if;
  old_expiry := u.license_expires_at;
  update pbb.users set license_expires_at = greatest(license_expires_at, now()) + make_interval(days => k.days)
   where id = u.id returning * into u;
  update pbb.activation_keys set redeemed_by = u.id, redeemed_at = now() where id = k.id;
  insert into pbb.redemptions (key_id, user_id, days, expires_before, expires_after, kind)
  values (k.id, u.id, k.days, old_expiry, u.license_expires_at, 'renewal');
  perform pbb.log(u.username, p_device, 'redeem', true, 'chave ' || k.key_hint || ', +' || k.days || ' dias');
  return json_build_object('ok', true, 'license_expires_at', u.license_expires_at,
                           'days_left', pbb.days_left(u.license_expires_at), 'added_days', k.days);
end $$;

-- Password change from a signed-in device: the vault (and optionally the synced settings) re-encrypted for the new
-- password arrive in p_vault and are swapped in the same transaction; null leaves them as they are. Every other
-- session ends; this device gets a new token.
create or replace function public.pbb_change_password(p_username text, p_device text, p_token text, p_current text,
  p_new text, p_vault json default null) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  u pbb.users;
  problem text;
begin
  select * into u from pbb.users where id = uid for update;
  if pbb.locked(u.username, null) then
    return pbb.deny(u.username, p_device, 'change_password', 'locked');
  end if;
  if not pbb.secret_ok(u, p_current) then
    return pbb.deny(u.username, p_device, 'change_password', 'bad_credentials', 'senha atual incorreta');
  end if;
  problem := pbb.password_problem(u.username, p_new);
  if problem is not null then
    return pbb.refusal('weak_password', problem);
  end if;
  if coalesce(json_typeof(p_vault), 'null') <> 'null' then
    perform pbb.replace_vault(uid, p_device, p_vault);
  end if;
  update pbb.users set key_hash = extensions.crypt(p_new, extensions.gen_salt('bf', 12)), key_hint = '', pw_kind = 'password',
                       must_change_password = false, password_changed_at = now(), key_rotated_at = now()
   where id = uid returning * into u;
  update pbb.devices set token_hash = null where user_id = uid and device_hash <> p_device;
  perform pbb.log(u.username, p_device, 'change_password', true, null);
  return (pbb.account_json(u) || jsonb_build_object('token', pbb.issue_token(uid, p_device, null)))::json;
end $$;

create or replace function public.pbb_settings_get(p_username text, p_device text, p_token text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  return json_build_object('ok', true, 'items', coalesce((
    select json_agg(json_build_object('name', s.name, 'blob', s.blob, 'updated_at', s.updated_at) order by s.name)
      from pbb.user_settings s where s.user_id = uid), '[]'::json));
end $$;

-- p_items: [{"name": "workspaces", "blob": "<ciphertext>"}, ...]; a null blob deletes that name.
create or replace function public.pbb_settings_put(p_username text, p_device text, p_token text, p_items json) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  it json;
  n int := 0;
begin
  if json_typeof(p_items) is distinct from 'array' or json_array_length(p_items) > 64 then
    raise exception 'lista de preferências inválida' using errcode = '22023';
  end if;
  for it in select * from json_array_elements(p_items) loop
    if it ->> 'blob' is null then
      delete from pbb.user_settings s where s.user_id = uid and s.name = it ->> 'name';
    else
      insert into pbb.user_settings (user_id, name, blob, updated_device)
      values (uid, it ->> 'name', it ->> 'blob', left(p_device, 12))
      on conflict (user_id, name) do update
        set blob = excluded.blob, updated_at = now(), updated_device = excluded.updated_device;
    end if;
    n := n + 1;
  end loop;
  if (select count(*) from pbb.user_settings s where s.user_id = uid) > 128 then
    raise exception 'limite de 128 preferências' using errcode = '22023';
  end if;
  return json_build_object('ok', true, 'count', n);
end $$;

create or replace function public.pbb_app_info() returns json
language sql stable security definer set search_path = '' as $$
  select json_build_object('ok', true, 'version', r.version, 'url', r.url, 'notes', r.notes, 'published_at', r.published_at)
    from (select 1) one left join pbb.app_release r on r.id = 1
$$;

-- ---------------------------------------------------------------- API new: administration

create or replace function public.pbb_admin_create_keys(p_admin text, p_device text, p_token text, p_days int,
  p_count int default 1, p_note text default null, p_valid_days int default null, p_purpose text default 'any') returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  aid uuid := pbb.admin_id(p_admin, p_device, p_token);
  k text;
  r pbb.activation_keys;
  made jsonb := '[]';
begin
  if p_days is null or p_days not between 1 and 3650 or coalesce(p_count, 0) not between 1 and 100
     or p_valid_days not between 1 and 3650 or coalesce(p_purpose, '') not in ('signup', 'renewal', 'any')
     or length(p_note) > 200 then
    raise exception 'parâmetros inválidos: dias 1-3650, quantidade 1-100, prazo 1-3650 dias, finalidade signup/renewal/any, observação até 200 caracteres'
      using errcode = '22023';
  end if;
  for i in 1..p_count loop
    k := pbb.new_activation_key();
    insert into pbb.activation_keys (key_hash, key_hint, days, note, created_by, valid_until, purpose)
    values (pbb.activation_key_hash(k), right(k, 4), p_days, nullif(btrim(p_note), ''), aid,
            now() + make_interval(days => p_valid_days), p_purpose)
    returning * into r;
    made := made || jsonb_build_array(jsonb_build_object('id', r.id, 'key', k, 'hint', r.key_hint, 'days', r.days,
                                                          'valid_until', r.valid_until, 'purpose', r.purpose));
  end loop;
  perform pbb.log(p_admin, p_device, 'create_keys', true, format('%s chave(s) de %s dias', p_count, p_days));
  return json_build_object('ok', true, 'keys', made);
end $$;

create or replace function public.pbb_admin_list_keys(p_admin text, p_device text, p_token text) returns json
language plpgsql volatile security definer set search_path = '' as $$
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  return json_build_object('ok', true, 'items', coalesce((
    select json_agg(json_build_object(
      'id', k.id, 'hint', k.key_hint, 'days', k.days, 'note', k.note, 'purpose', k.purpose,
      'status', case when k.redeemed_at is not null then 'usada'
                     when k.revoked_at is not null then 'revogada'
                     when k.valid_until <= now() then 'vencida'
                     else 'disponivel' end,
      'created_at', k.created_at, 'valid_until', k.valid_until,
      'redeemed_by', (select u.username from pbb.users u where u.id = k.redeemed_by), 'redeemed_at', k.redeemed_at)
      order by k.id desc)
    from pbb.activation_keys k), '[]'::json));
end $$;

-- Only a key nobody has used yet; the update waits for a signup holding the key's row lock and then re-checks it.
create or replace function public.pbb_admin_revoke_key(p_admin text, p_device text, p_token text, p_key_id bigint) returns json
language plpgsql volatile security definer set search_path = '' as $$
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  update pbb.activation_keys set revoked_at = now() where id = p_key_id and redeemed_at is null and revoked_at is null;
  if not found then
    raise exception 'chave inexistente, já usada ou já revogada' using errcode = '22023';
  end if;
  perform pbb.log(p_admin, p_device, 'revoke_key', true, 'chave ' || p_key_id);
  return json_build_object('ok', true);
end $$;

-- p_expires_at null = no expiry.
create or replace function public.pbb_admin_set_license(p_admin text, p_device text, p_token text, p_username text,
  p_expires_at timestamptz) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid;
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  update pbb.users set license_expires_at = p_expires_at where lower(username) = lower(p_username) returning id into uid;
  if uid is null then
    raise exception 'usuário % não existe', p_username using errcode = '22023';
  end if;
  perform pbb.log(p_username, null, 'set_license', true,
                  coalesce(p_expires_at::text, 'sem vencimento') || ' por ' || p_admin);
  return json_build_object('ok', true, 'license_expires_at', p_expires_at, 'days_left', pbb.days_left(p_expires_at));
end $$;

-- Temporary password (shown once, typed like a personal key); the user must choose a new password at the next
-- sign-in. The old vault can no longer be opened.
create or replace function public.pbb_admin_reset_password(p_admin text, p_device text, p_token text, p_username text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid;
  k text;
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  select id into uid from pbb.users where lower(username) = lower(p_username);
  if uid is null then
    raise exception 'usuário % não existe', p_username using errcode = '22023';
  end if;
  k := pbb.reset_secret(uid);
  perform pbb.log(p_username, null, 'reset_password', true, 'por ' || p_admin);
  return json_build_object('ok', true, 'username', p_username, 'temp_password', k);
end $$;

create or replace function public.pbb_admin_events(p_admin text, p_device text, p_token text, p_limit int default 200) returns json
language plpgsql volatile security definer set search_path = '' as $$
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  return json_build_object('ok', true, 'items', coalesce((
    select json_agg(json_build_object('at', e.at, 'username', e.username, 'device', left(e.device_hash, 12),
                                      'action', e.action, 'ok', e.ok, 'reason', e.reason) order by e.at desc, e.id desc)
      from (select * from pbb.auth_events order by at desc, id desc
             limit least(greatest(coalesce(p_limit, 200), 1), 1000)) e), '[]'::json));
end $$;

create or replace function public.pbb_admin_set_release(p_admin text, p_device text, p_token text, p_version text,
  p_url text default null, p_notes text default null) returns json
language plpgsql volatile security definer set search_path = '' as $$
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  insert into pbb.app_release (id, version, url, notes, published_at)
  values (1, p_version, nullif(btrim(p_url), ''), nullif(btrim(p_notes), ''), now())
  on conflict (id) do update
    set version = excluded.version, url = excluded.url, notes = excluded.notes, published_at = excluded.published_at;
  perform pbb.log(p_admin, p_device, 'set_release', true, p_version);
  return json_build_object('ok', true);
exception when check_violation or not_null_violation then
  raise exception 'versão (ex.: 1.2.3), link (https://...) ou notas (até 4000 caracteres) inválidos' using errcode = '22023';
end $$;

-- ---------------------------------------------------------------- permissions

-- Helpers and tables stay private; the new entry points are callable only with the publishable (anon) key.
revoke all on all functions in schema pbb from public, anon, authenticated;
revoke all on function public.pbb_login(text, text, text, text), public.pbb_signup(text, text, text, text, text, text),
  public.pbb_redeem_key(text, text, text, text), public.pbb_change_password(text, text, text, text, text, json),
  public.pbb_settings_get(text, text, text), public.pbb_settings_put(text, text, text, json), public.pbb_app_info(),
  public.pbb_admin_create_keys(text, text, text, int, int, text, int, text), public.pbb_admin_list_keys(text, text, text),
  public.pbb_admin_revoke_key(text, text, text, bigint), public.pbb_admin_set_license(text, text, text, text, timestamptz),
  public.pbb_admin_reset_password(text, text, text, text), public.pbb_admin_events(text, text, text, int),
  public.pbb_admin_set_release(text, text, text, text, text, text) from public, authenticated;
grant execute on function public.pbb_login(text, text, text, text), public.pbb_signup(text, text, text, text, text, text),
  public.pbb_redeem_key(text, text, text, text), public.pbb_change_password(text, text, text, text, text, json),
  public.pbb_settings_get(text, text, text), public.pbb_settings_put(text, text, text, json), public.pbb_app_info(),
  public.pbb_admin_create_keys(text, text, text, int, int, text, int, text), public.pbb_admin_list_keys(text, text, text),
  public.pbb_admin_revoke_key(text, text, text, bigint), public.pbb_admin_set_license(text, text, text, text, timestamptz),
  public.pbb_admin_reset_password(text, text, text, text), public.pbb_admin_events(text, text, text, int),
  public.pbb_admin_set_release(text, text, text, text, text, text) to anon;
