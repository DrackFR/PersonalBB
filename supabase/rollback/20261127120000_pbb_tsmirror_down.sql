-- Rollback of 20261127120000_pbb_tsmirror (not a migration: run it by hand, in one transaction, only if the mirror
-- must go). It removes every object of that migration and nothing else; the accounts schema is left exactly as before.
--
-- Data loss: the catalogue of remote objects (pbb.ts_object), the per-account prefixes, caps and key tags. The objects
-- in the Storage bucket are NOT touched by SQL (deleting storage.objects rows from SQL leaves billed files nobody can
-- reach): empty and delete the bucket from the dashboard (Storage -> pbb-tsstore -> Empty bucket, then Delete bucket)
-- BEFORE running this script if the data should go too, and undeploy the Edge Function pbb-tsstore
-- (`supabase functions delete pbb-tsstore`). Without the catalogue the objects cannot be listed by the app any more.
-- Export the catalogue first if it may be needed again: copy (select * from pbb.ts_object) to a file.
--
-- The mirror key stays in each user's vault as the item VAULT_TSMIRROR_KEY (harmless; a newer worker re-uses it).

drop function public.pbb_ts_status(text, text, text), public.pbb_ts_init(text, text, text, text),
  public.pbb_ts_begin(text, text, text, text, json), public.pbb_ts_commit(text, text, text, json),
  public.pbb_ts_list(text, text, text, bigint, int), public.pbb_ts_mark(text, text, text, json, text),
  public.pbb_ts_retire(text, text, text, json, text), public.pbb_ts_unretire(text, text, text, json),
  public.pbb_ts_authorize(text, text, text, text, json), public.pbb_ts_purged(text, text, text, json),
  public.pbb_admin_ts_set_cap(text, text, text, text, bigint), public.pbb_admin_ts_usage(text, text, text);

drop function pbb.ts_used(uuid), pbb.ts_project_used(), pbb.ts_cap(uuid), pbb.ts_ids(json),
  pbb.ts_stored_size(text, text), pbb.ts_view(pbb.ts_object), pbb.ts_refusal(uuid, text);

drop table pbb.ts_object;
drop table pbb.ts_account;
drop table pbb.ts_config;
drop sequence pbb.ts_seq;

-- The audit rows the mirror wrote (action ts_*) stay in pbb.auth_events, like every other event.
