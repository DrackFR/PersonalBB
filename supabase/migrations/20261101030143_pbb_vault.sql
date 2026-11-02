-- Per-user API key vault. The worker encrypts every value end to end with a key derived from the user's personal
-- key before sending it: the server only ever stores ciphertext plus a check tag that lets a device tell whether its
-- local vault key matches (it does not after an admin key reset; the user then re-saves the keys).
create table pbb.vault_meta (
  user_id uuid primary key references pbb.users(id) on delete cascade,
  check_tag text not null check (length(check_tag) between 16 and 200),
  created_at timestamptz not null default now()
);
create table pbb.vault (
  user_id uuid not null references pbb.users(id) on delete cascade,
  name text not null check (name ~ '^[A-Z][A-Z0-9_]{1,63}$'),
  blob text not null check (length(blob) between 16 and 16384),
  updated_at timestamptz not null default now(),
  updated_device text,
  primary key (user_id, name)
);
alter table pbb.vault_meta enable row level security;
alter table pbb.vault enable row level security;

create or replace function public.pbb_vault_get(p_username text, p_device text, p_token text)
returns json language plpgsql security definer set search_path to '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  return json_build_object(
    'check', (select check_tag from pbb.vault_meta where user_id = uid),
    'items', coalesce((select json_agg(json_build_object('name', name, 'blob', blob, 'updated_at', updated_at) order by name)
                         from pbb.vault where user_id = uid), '[]'::json));
end $$;

-- p_items: [{"name": "BRAPI_TOKEN", "blob": "<ciphertext>"}, ...]; a null blob deletes that name.
create or replace function public.pbb_vault_put(p_username text, p_device text, p_token text, p_check text, p_items json)
returns json language plpgsql security definer set search_path to '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
  cur text;
  it json;
  n int := 0;
begin
  select check_tag into cur from pbb.vault_meta where user_id = uid;
  if cur is null then
    insert into pbb.vault_meta (user_id, check_tag) values (uid, p_check);
  elsif cur <> p_check then
    raise exception 'cofre cifrado com outra chave pessoal: redefina o cofre' using errcode = '22023';
  end if;
  if json_typeof(p_items) <> 'array' or json_array_length(p_items) > 64 then
    raise exception 'lista de chaves invalida' using errcode = '22023';
  end if;
  for it in select * from json_array_elements(p_items) loop
    if it->>'blob' is null then
      delete from pbb.vault where user_id = uid and name = it->>'name';
    else
      insert into pbb.vault (user_id, name, blob, updated_device) values (uid, it->>'name', it->>'blob', left(p_device, 12))
      on conflict (user_id, name) do update set blob = excluded.blob, updated_at = now(), updated_device = excluded.updated_device;
    end if;
    n := n + 1;
  end loop;
  if (select count(*) from pbb.vault where user_id = uid) > 64 then
    raise exception 'limite de 64 chaves' using errcode = '22023';
  end if;
  perform pbb.log(p_username, p_device, 'vault_put', true, n || ' itens');
  return json_build_object('ok', true, 'count', n);
end $$;

-- Wipes the user's vault (after a personal key reset the old ciphertext cannot be read any more).
create or replace function public.pbb_vault_reset(p_username text, p_device text, p_token text)
returns json language plpgsql security definer set search_path to '' as $$
declare
  uid uuid := pbb.session_user_id(p_username, p_device, p_token);
begin
  delete from pbb.vault where user_id = uid;
  delete from pbb.vault_meta where user_id = uid;
  perform pbb.log(p_username, p_device, 'vault_reset', true, null);
  return json_build_object('ok', true);
end $$;

revoke all on function public.pbb_vault_get(text, text, text) from public;
revoke all on function public.pbb_vault_put(text, text, text, text, json) from public;
revoke all on function public.pbb_vault_reset(text, text, text) from public;
grant execute on function public.pbb_vault_get(text, text, text) to anon;
grant execute on function public.pbb_vault_put(text, text, text, text, json) to anon;
grant execute on function public.pbb_vault_reset(text, text, text) to anon;
