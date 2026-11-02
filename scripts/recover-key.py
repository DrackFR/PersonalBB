"""Recover a PersonalBB account whose personal key was lost (e.g. the only administrator).

Two steps, run by the account owner on their own computer:

  python scripts/recover-key.py prepare
      Generates a random recovery code, keeps it in a local file and prints only its SHA-256. Send that hash to
      the operator, who registers it in the accounts database (valid for 1 hour, single use).

  python scripts/recover-key.py redeem <username>
      Trades the saved code for a new personal key, printed here once. Write it down, then sign in with it as the
      password; the app then asks for a new password (accounts v2: recovery sets must_change_password).
      The local code file is deleted afterwards.

The operator never sees the code or the new key: only the hash travels.
"""

import hashlib
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

AUTH_URL = os.environ.get("PERSONALBB_AUTH_URL", "https://afspvnkjhddzpspdonhg.supabase.co")
AUTH_KEY = os.environ.get("PERSONALBB_AUTH_KEY", "sb_publishable_i935_YPx5r1gxPDUJuNb6Q_WcaVVS0M")
CODE_FILE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PersonalBB" / "recovery-code.txt"


def prepare() -> None:
    code = secrets.token_urlsafe(32)
    CODE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CODE_FILE.write_text(code, encoding="utf-8")
    print("Código salvo neste computador. Envie ao operador SOMENTE esta linha (hash SHA-256):")
    print()
    print(hashlib.sha256(code.encode()).hexdigest())


def redeem(username: str) -> None:
    if not CODE_FILE.exists():
        sys.exit("Nenhum código salvo: rode primeiro  python scripts/recover-key.py prepare")
    code = CODE_FILE.read_text(encoding="utf-8").strip()
    req = urllib.request.Request(f"{AUTH_URL}/rest/v1/rpc/pbb_recover_key", method="POST",
                                 data=json.dumps({"p_username": username, "p_code": code}).encode(),
                                 headers={"apikey": AUTH_KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"Recusado: {json.loads(e.read() or b'{}').get('message', e.reason)}")
    CODE_FILE.unlink(missing_ok=True)
    print(f"Usuário: {out['username']}")
    print(f"Nova chave pessoal (anote agora, ela não aparece de novo): {out['key']}")
    print("Abra o PersonalBB e entre com esse usuário, digitando essa chave no campo senha: o app pede em seguida")
    print("uma senha nova. As chaves de API salvas na conta precisam ser cadastradas de novo (SOURCES).")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "prepare":
        prepare()
    elif len(sys.argv) >= 3 and sys.argv[1] == "redeem":
        redeem(sys.argv[2])
    else:
        sys.exit(__doc__)
