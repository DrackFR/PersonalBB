-- Rollback of 20261102120000_pbb_auth_v2 (not a migration: run it by hand, in one transaction, only if v2 must go).
-- It restores the pre-v2 schema exactly (the function bodies below are the last pre-v2 definitions, verbatim).
-- Data loss: activation keys, redemptions, synced settings and the published release are dropped, and the license,
-- password and forced-change columns go with them. The old schema has no expiry, so every account that had a license
-- (license_expires_at set, expired or not) is disabled and its sessions are ended before the column goes; otherwise its
-- tokens, or its password through the old pbb_activate, would give it lifetime access. To let one back in, give it a
-- new key with pbb_admin_reset_key (which does not re-enable) and then pbb_admin_set_disabled(..., false).
-- Lifetime accounts keep their sessions; those that set a password (pw_kind = 'password') cannot sign in again with
-- the old functions, which compare a normalised personal key, until they get a new key with pbb_admin_reset_key.

drop function public.pbb_login(text, text, text, text), public.pbb_signup(text, text, text, text, text, text),
  public.pbb_redeem_key(text, text, text, text), public.pbb_change_password(text, text, text, text, text, json),
  public.pbb_settings_get(text, text, text), public.pbb_settings_put(text, text, text, json), public.pbb_app_info(),
  public.pbb_admin_create_keys(text, text, text, int, int, text, int, text), public.pbb_admin_list_keys(text, text, text),
  public.pbb_admin_revoke_key(text, text, text, bigint), public.pbb_admin_set_license(text, text, text, text, timestamptz),
  public.pbb_admin_reset_password(text, text, text, text), public.pbb_admin_events(text, text, text, int),
  public.pbb_admin_set_release(text, text, text, text, text, text);

-- from 20261028203555_pbb_accounts.sql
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

-- from 20261028203555_pbb_accounts.sql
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

-- from 20261028203555_pbb_accounts.sql
create or replace function public.pbb_status() returns json
language sql stable security definer set search_path = '' as $$
  select json_build_object('has_users', exists (select 1 from pbb.users), 'server_time', now())
$$;

-- from 20261028203904_pbb_activate_keeps_failure_log.sql
create or replace function public.pbb_activate(p_username text, p_key text, p_device text, p_label text default null) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  u pbb.users;
  fails int;
  active int;
  tok text;
begin
  if coalesce(p_device, '') !~ '^[0-9a-f]{64}$' then
    return json_build_object('ok', false, 'error', 'dispositivo invalido');
  end if;
  select count(*) into fails from pbb.auth_events
   where lower(username) = lower(p_username) and action = 'activate' and not ok and at > now() - interval '15 minutes';
  if fails >= 8 then
    perform pbb.log(p_username, p_device, 'activate', false, 'bloqueado');
    return json_build_object('ok', false, 'error', 'muitas tentativas; tente de novo em 15 minutos');
  end if;
  select * into u from pbb.users where lower(username) = lower(p_username);
  if not found or u.key_hash <> extensions.crypt(pbb.norm_key(p_key), u.key_hash) then
    perform pbb.log(p_username, p_device, 'activate', false, 'credenciais');
    return json_build_object('ok', false, 'error', 'usuario ou chave invalidos');
  end if;
  if u.disabled then
    perform pbb.log(p_username, p_device, 'activate', false, 'desativado');
    return json_build_object('ok', false, 'error', 'usuario desativado');
  end if;
  if not exists (select 1 from pbb.devices where user_id = u.id and device_hash = p_device and not revoked) then
    select count(*) into active from pbb.devices where user_id = u.id and not revoked;
    if active >= u.max_devices then
      perform pbb.log(p_username, p_device, 'activate', false, 'limite de dispositivos');
      return json_build_object('ok', false, 'error',
        format('limite de %s dispositivos atingido; peca ao administrador para liberar um', u.max_devices));
    end if;
  end if;
  tok := encode(extensions.gen_random_bytes(32), 'hex');
  insert into pbb.devices (user_id, device_hash, label, token_hash, token_issued_at)
  values (u.id, p_device, left(p_label, 80), pbb.sha256(tok), now())
  on conflict (user_id, device_hash) do update
    set token_hash = excluded.token_hash, token_issued_at = now(), last_seen = now(), revoked = false,
        label = coalesce(excluded.label, pbb.devices.label);
  perform pbb.log(u.username, p_device, 'activate', true, null);
  return json_build_object('ok', true, 'username', u.username, 'display_name', u.display_name, 'role', u.role, 'token', tok);
end $$;

-- from 20261028203555_pbb_accounts.sql
create or replace function public.pbb_check(p_username text, p_device text, p_token text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  u pbb.users;
begin
  select * into u from pbb.users where id = uid;
  return json_build_object('username', u.username, 'display_name', u.display_name, 'role', u.role, 'ok', true);
end $$;

-- from 20261028203555_pbb_accounts.sql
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

-- from 20261028203555_pbb_accounts.sql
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

-- from 20261028203638_pbb_reset_key_ends_sessions.sql
create or replace function public.pbb_admin_reset_key(p_admin text, p_device text, p_token text, p_username text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  k text := pbb.new_key();
  uid uuid;
begin
  perform pbb.admin_id(p_admin, p_device, p_token);
  update pbb.users set key_hash = extensions.crypt(pbb.norm_key(k), extensions.gen_salt('bf', 10)), key_hint = right(k, 4),
                       key_rotated_at = now()
   where lower(username) = lower(p_username)
  returning id into uid;
  if uid is null then
    raise exception 'usuario % nao existe', p_username using errcode = '22023';
  end if;
  update pbb.devices set token_hash = null where user_id = uid;
  perform pbb.log(p_username, null, 'reset_key', true, 'por ' || p_admin);
  return json_build_object('username', p_username, 'key', k);
end $$;

-- from 20261101033950_pbb_recovery_codes.sql
create or replace function public.pbb_recover_key(p_username text, p_code text)
returns json language plpgsql security definer set search_path to '' as $$
declare
  u pbb.users;
  r pbb.recovery;
  k text := pbb.new_key();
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
  update pbb.users set key_hash = extensions.crypt(pbb.norm_key(k), extensions.gen_salt('bf', 10)), key_hint = right(k, 4),
                       key_rotated_at = now(), disabled = false
   where id = u.id;
  update pbb.devices set token_hash = null where user_id = u.id;
  perform pbb.log(u.username, null, 'recover', true, null);
  return json_build_object('username', u.username, 'key', k);
end $$;

drop function pbb.sign_in(text, text, text, text, text), pbb.reset_secret(uuid), pbb.replace_vault(uuid, text, json),
  pbb.issue_token(uuid, text, text), pbb.device_slot_free(pbb.users, text), pbb.account_json(pbb.users),
  pbb.key_refusal(pbb.activation_keys, text), pbb.deny(text, text, text, text, text), pbb.refusal(text, text),
  pbb.locked(text, text), pbb.days_left(timestamptz), pbb.license_ok(timestamptz), pbb.password_problem(text, text),
  pbb.secret_ok(pbb.users, text), pbb.secret_probe(text, text), pbb.activation_key_hash(text),
  pbb.norm_activation_key(text), pbb.new_activation_key();

update pbb.devices d set token_hash = null from pbb.users u where u.id = d.user_id and u.license_expires_at is not null;
update pbb.users set disabled = true where license_expires_at is not null;

drop table pbb.redemptions, pbb.user_settings, pbb.app_release;
alter table pbb.users
  drop column pw_kind,
  drop column must_change_password,
  drop column license_expires_at,
  drop column activation_key_id,
  drop column password_changed_at;
drop table pbb.activation_keys;
drop index pbb.auth_events_device_at;
