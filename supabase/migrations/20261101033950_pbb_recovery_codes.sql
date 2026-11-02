-- Offline recovery for a locked-out user (e.g. the only admin lost their key). The operator inserts only the SHA-256
-- of a random code that the user generated on their own computer; the user redeems the code for a new personal key,
-- which is returned to them alone. Codes are single-use and expire.
create table pbb.recovery (
  id bigint generated always as identity primary key,
  user_id uuid not null references pbb.users(id) on delete cascade,
  code_hash text not null check (code_hash ~ '^[0-9a-f]{64}$'),
  expires_at timestamptz not null,
  used_at timestamptz,
  created_at timestamptz not null default now()
);
alter table pbb.recovery enable row level security;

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

revoke all on function public.pbb_recover_key(text, text) from public;
revoke execute on function public.pbb_recover_key(text, text) from authenticated;
grant execute on function public.pbb_recover_key(text, text) to anon;
