-- The app signs in with its own keys (pbb_*), not Supabase Auth: only the anon role needs the entry points.
revoke execute on function public.pbb_bootstrap_admin(text, text), public.pbb_status(), public.pbb_activate(text, text, text, text),
  public.pbb_check(text, text, text), public.pbb_logout(text, text, text),
  public.pbb_admin_create_user(text, text, text, text, text, text, int, text), public.pbb_admin_list_users(text, text, text),
  public.pbb_admin_set_disabled(text, text, text, text, boolean), public.pbb_admin_reset_key(text, text, text, text),
  public.pbb_admin_revoke_device(text, text, text, text, text) from authenticated;
