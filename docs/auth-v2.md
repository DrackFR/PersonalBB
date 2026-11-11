# Contas v2 — login com senha, chaves de ativação e licença por prazo

Decidido em 2026-11-02. O app continua **privado** (não será distribuído ao público). Este documento é a
especificação que o código segue; a seção "Contrato" é a fonte de verdade para SQL, worker e interface.

## Objetivos
1. Login real: usuário + **senha escolhida pelo usuário** (não mais só a chave pessoal gerada).
2. **Chaves de ativação** criadas pelo administrador, cada uma com uma licença de **N dias**. Quem cria a conta
   precisa informar uma chave válida antes de concluir; a chave fica vinculada àquela conta.
3. Licença com vencimento: ao vencer, o app bloqueia e pede uma nova chave (renovação soma dias).
4. **Nada muda para as contas atuais**: o mesmo usuário e a mesma chave pessoal continuam entrando; o cofre de chaves
   de API continua abrindo; as sessões já abertas continuam válidas; contas atuais ficam **sem vencimento**.
5. Compatibilidade: o app já instalado (cliente antigo, que chama `pbb_activate`/`pbb_check`) continua funcionando.

## Modelo de dados (esquema privado `pbb`, RLS ligado, sem políticas — só as funções `public.pbb_*` acessam)

`pbb.users` ganha colunas (todas com valor padrão que preserva o comportamento atual):

| coluna | tipo | padrão | significado |
|---|---|---|---|
| `pw_kind` | text, `key` ou `password` | `'key'` | `key` = segredo antigo (chave pessoal; comparada após `pbb.norm_key`: maiúsculas, sem espaços). `password` = senha do usuário, comparada **exatamente** |
| `must_change_password` | boolean | `false` | obriga a trocar a senha no próximo login (senha temporária) |
| `license_expires_at` | timestamptz, nulo | `null` | `null` = sem vencimento |
| `activation_key_id` | bigint, nulo | `null` | chave usada na criação da conta |
| `password_changed_at` | timestamptz, nulo | `null` | |

O hash continua em `key_hash` (bcrypt via `extensions.crypt`). Senhas novas usam `gen_salt('bf', 12)`.

`pbb.activation_keys` (nova):
`id bigint identity pk`, `key_hash text unique` (SHA-256 hex da chave normalizada), `key_hint text` (4 últimos),
`days int check (days between 1 and 3650)`, `note text`, `created_by uuid → users`, `created_at timestamptz`,
`valid_until timestamptz null` (prazo para resgatar), `redeemed_by uuid null → users`, `redeemed_at timestamptz null`,
`revoked_at timestamptz null`, `purpose text check in ('signup','renewal','any') default 'any'`.

`pbb.redemptions` (nova, histórico): `id`, `key_id → activation_keys`, `user_id → users`, `at`, `days`,
`expires_before timestamptz null`, `expires_after timestamptz null`, `kind text` (`signup`|`renewal`).

`pbb.user_settings` (nova, sincronização de preferências cifradas): `user_id → users`, `name text`
(`^[a-z][a-z0-9._-]{1,63}$`), `blob text` (16..262144), `updated_at`, `updated_device text`; pk (`user_id`,`name`).
O conteúdo é cifrado no worker com a mesma chave do cofre (o banco só guarda texto cifrado; a senha, da qual a chave
do cofre deriva, passa pelo servidor no login — garantia e limites em `docs/vault-crypto-review.md`).

`pbb.app_release` (nova, linha única `id = 1`): `version text`, `url text`, `notes text`, `published_at timestamptz`.

### Formato da chave de ativação
`PBB-XXXXX-XXXXX-XXXXX-XXXXX` — 20 caracteres Crockford base32 (≈100 bits), gerados com `gen_random_bytes`.
Normalização para hash: maiúsculas, remove tudo que não é `[A-Z0-9]`, remove o prefixo `PBB` se presente; mapeia
`O→0`, `I→1`, `L→1` (Crockford). A chave em claro aparece **uma única vez**, no retorno de `pbb_admin_create_keys`.

## Regras
- **Usuário**: `^[A-Za-z0-9._-]{3,32}$`, único sem diferenciar maiúsculas.
- **Senha**: 10 a 72 **bytes** (limite do bcrypt), diferente do nome de usuário (sem diferenciar maiúsculas), não pode
  ser um único caractere repetido. A interface também mostra a força da senha.
- **Bloqueio**: 8 falhas em 15 min por usuário (login/ativação/renovação/troca de senha) **ou** por dispositivo
  (cadastro/renovação) → recusa por 15 min. Recusas devolvem `{"ok": false, "error", "code"}` (não exceção) para o
  registro da falha não ser desfeito.
- **Enumeração**: usuário inexistente também paga o custo do bcrypt (compara com um hash fictício) e recebe a mesma
  mensagem "usuário ou senha inválidos".
- **Sessão**: token aleatório de 32 bytes por dispositivo, guardado só como SHA-256. Inválida se: dispositivo
  revogado, token trocado, emitido antes de `key_rotated_at` (troca/redefinição de senha), **ociosa há mais de 60 dias**,
  usuário desativado ou **licença vencida**.
- **Licença**: `license_expires_at` nulo = sem vencimento. Cadastro: `now() + days`. Renovação:
  `greatest(license_expires_at, now()) + days`. Renovar conta sem vencimento é recusado (não gasta a chave).
- **Offline**: o worker aceita uma sessão confirmada nos últimos 30 dias sem servidor, **mas nunca além do vencimento
  da licença** conhecido.
- **Cofre**: para `pw_kind = key` a chave do cofre continua `scrypt(norm_key(segredo), "personalbb-vault|<usuário>")`
  (o cofre atual continua abrindo). Para `pw_kind = password`: `scrypt(senha exata, "personalbb-vault-v2|<usuário>")`.
  Ao trocar a senha, o worker decifra todos os itens com a chave antiga, cifra com a nova e envia tudo **na mesma
  chamada** de `pbb_change_password` (troca atômica do cofre e da senha).
- **Redefinição pelo administrador**: gera senha temporária (`pw_kind = key`, `must_change_password = true`), encerra
  todas as sessões; o cofre antigo não pode mais ser lido (o usuário recria as chaves de API) — avisar na interface.
- Todas as ações vão para `pbb.auth_events`.

## Contrato (funções `public.pbb_*`, `SECURITY DEFINER`, `search_path = ''`, executáveis só por `anon`)

Mantidas e compatíveis (mesma assinatura): `pbb_status()`, `pbb_bootstrap_admin`, `pbb_activate`, `pbb_check`,
`pbb_logout`, `pbb_admin_create_user`, `pbb_admin_list_users`, `pbb_admin_set_disabled`, `pbb_admin_reset_key`,
`pbb_admin_revoke_device`, `pbb_recover_key`, `pbb_vault_get/put/reset`. Mudanças internas:
`pbb_activate` passa a verificar pelo `pw_kind` e a recusar licença vencida (`code = license_expired`);
`pbb_check` devolve também `license_expires_at`, `days_left`, `must_change_password`, `pw_kind`;
`pbb_status` devolve também `signup: true`; `pbb_admin_list_users` devolve também `license_expires_at`,
`pw_kind`, `must_change_password`, `activation_key_hint`, `last_login`;
`pbb_admin_reset_key`, `pbb_recover_key`, `pbb_admin_create_user` e `pbb_bootstrap_admin` gravam `pw_kind = 'key'`
(reset/recuperação/criação pelo admin também `must_change_password = true`; bootstrap não).

Novas:

| função | parâmetros | retorno (`ok: true` …) |
|---|---|---|
| `pbb_login` | `p_username, p_password, p_device, p_label` | `username, display_name, role, token, pw_kind, must_change_password, license_expires_at, days_left` |
| `pbb_signup` | `p_username, p_password, p_activation_key, p_device, p_label, p_display` | igual a `pbb_login` |
| `pbb_redeem_key` | `p_username, p_password, p_activation_key, p_device` | `license_expires_at, days_left, added_days` |
| `pbb_change_password` | `p_username, p_device, p_token, p_current, p_new, p_vault json` (`{"check", "items":[{"name","blob"}]}` ou `null`) | `token` (novo, deste dispositivo), `pw_kind = password` |
| `pbb_settings_get` | `p_username, p_device, p_token` | `items: [{name, blob, updated_at}]` |
| `pbb_settings_put` | `p_username, p_device, p_token, p_items json` (`blob` nulo apaga) | `count` |
| `pbb_app_info` | — | `version, url, notes, published_at` |
| `pbb_admin_create_keys` | `p_admin, p_device, p_token, p_days, p_count, p_note, p_valid_days, p_purpose` | `keys: [{id, key, hint, days, valid_until, purpose}]` |
| `pbb_admin_list_keys` | `p_admin, p_device, p_token` | `items: [{id, hint, days, note, purpose, status (disponivel/usada/revogada/vencida), created_at, valid_until, redeemed_by, redeemed_at}]` |
| `pbb_admin_revoke_key` | `p_admin, p_device, p_token, p_key_id` | `ok` (só chave não usada) |
| `pbb_admin_set_license` | `p_admin, p_device, p_token, p_username, p_expires_at` (nulo = sem vencimento) | `license_expires_at` |
| `pbb_admin_reset_password` | `p_admin, p_device, p_token, p_username` | `temp_password` (uma vez) |
| `pbb_admin_events` | `p_admin, p_device, p_token, p_limit` | `items: [{at, username, device, action, ok, reason}]` |
| `pbb_admin_set_release` | `p_admin, p_device, p_token, p_version, p_url, p_notes` | `ok` |

Recusas: `{"ok": false, "error": "<mensagem em pt-BR>", "code": "<bad_credentials|locked|disabled|device_limit|license_expired|invalid_key|key_used|key_revoked|key_expired|username_taken|weak_password|invalid_username|lifetime>"}`.
Erros de sessão continuam como exceção (`28000 sessao invalida`), como hoje.

## Worker (`license.py`, `vault.py`, novo `settingsync.py`)
Rotas (todas sob `/api/license/`, abertas no portão; as de admin validam a sessão no servidor):
`GET status` (inclui `license_expires_at`, `days_left`, `license_warning` quando ≤ 15 dias, `license_expired`,
`must_change_password`, `pw_kind`), `POST login {username, password}`, `POST activate` (alias antigo, `key`),
`POST signup {username, password, display_name, activation_key}`, `POST redeem {username, password, activation_key}`,
`POST password {current, new}`, `POST logout`, `POST bootstrap`;
admin: `GET users`, `POST users`, `POST users/<u>/disable|reset|revoke|license|password-reset`, `GET keys`,
`POST keys {days, count, note, valid_days, purpose}`, `POST keys/<id>/revoke`, `GET events`, `POST release`.
Outras: `GET /api/app/info` (versão publicada × versão local), `GET|POST /api/settings/sync`.

## Interface
- **Tela de entrada** com abas *Entrar* / *Criar conta*. Criar conta em 2 passos: (1) usuário, nome, senha +
  confirmação com medidor de força; (2) chave de ativação `PBB-…` (campo formatado) → *Criar conta*.
  Mostrar/ocultar senha, aviso de Caps Lock, mensagens por `code`.
- **Licença vencida** no login: tela de renovação (usuário e senha já preenchidos + nova chave).
- **Troca obrigatória** de senha quando `must_change_password`.
- **Menu do usuário**: "Licença válida até dd/mm/aaaa (N dias)" ou "sem vencimento", *Alterar senha*,
  *Renovar licença*, *Sair*; faixa de aviso quando faltam ≤ 15 dias.
- **USERS** (admin) com abas *Usuários* (licença, último acesso, definir vencimento +30/+90/+365/data/sem vencimento,
  senha temporária, desativar, liberar computador), *Chaves de ativação* (gerar N chaves de D dias com observação e
  prazo de resgate — exibidas uma vez com botão copiar; lista com situação e revogar) e *Eventos*.
- Checkout de desenvolvimento continua sem login obrigatório.

## Testes
- SQL: `supabase/tests/test_auth_sql.py` sobe um Postgres temporário (`initdb`, se disponível; senão pula), aplica
  as migrações de `supabase/migrations/` e roda os cenários (conta legada entra com a chave; cadastro com chave;
  chave não reutilizável; licença vencida bloqueia login e sessão; renovação soma dias; troca de senha re-cifra o
  cofre atomicamente; bloqueio após 8 falhas; enumeração; permissões: nenhuma tabela/ajudante acessível por `anon`).
- Worker: `sidecar/tests/test_license.py` e `test_vault.py` com servidor falso.
