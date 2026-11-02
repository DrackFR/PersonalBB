-- Failed sign-ins must be recorded (they drive the 15-minute lockout). Raising would roll the log row back,
-- so refusals return {"ok": false, "error": ...} and the transaction commits.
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
revoke all on function public.pbb_activate(text, text, text, text) from public, authenticated;
grant execute on function public.pbb_activate(text, text, text, text) to anon;
