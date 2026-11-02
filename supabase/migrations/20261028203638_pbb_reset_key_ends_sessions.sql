-- A key reset ends every session of that user explicitly (not only by timestamp comparison).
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
revoke all on function public.pbb_admin_reset_key(text, text, text, text) from public, authenticated;
grant execute on function public.pbb_admin_reset_key(text, text, text, text) to anon;
