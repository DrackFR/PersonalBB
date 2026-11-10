"""Credential masking shared by the diagnostic bundle, the request log and the raw-file cache.

A leaf module (stdlib re/os only, no personalbb_worker imports) so net.py, app.py and diag.py can all use it without
import cycles. redact() masks known secret values and anything shaped like a credential (bearer tokens, JWTs,
sb_publishable_/sb_secret_ keys, long hex or base64 runs, keyed query parameters); redact_url() masks only the
values of keyed query parameters and URL user-info passwords, leaving the rest of a URL or request line readable.
"""

import os
import re

MASK = "‹redacted›"

# Query-parameter names whose value is a credential (case-insensitive, matched as whole names). Covers the providers
# this worker calls: Tiingo/Finnhub/brapi `token`, FRED/ALFRED `api_key`, Alpha Vantage `apikey`, BEA `UserID`,
# BLS `registrationkey`, signed URLs (`sig`, `signature`, X-Amz-*), OAuth (`access_token`, `client_secret`…).
KEYED_PARAMS = (
    "token", "access_token", "refresh_token", "id_token", "auth", "auth_token", "authtoken", "session", "sessionid",
    "session_id", "jwt", "apikey", "api_key", "api-key", "x-api-key", "key", "app_key", "appkey", "appid",
    "client_secret", "password", "passwd", "pwd", "pass", "secret", "sig", "signature", "x-amz-signature",
    "x-amz-credential", "x-amz-security-token", "userid", "registrationkey",
)
_KEYED = "|".join(re.escape(n) for n in sorted(KEYED_PARAMS, key=len, reverse=True))

# Value of a keyed parameter: up to the next separator, quote, fragment or whitespace.
_QUERY_PARAM = re.compile(rf"(?i)([?&;]\s*(?:{_KEYED})=)[^&;\s\"'#]+")
# scheme://user:password@host -> keep the user, mask the password.
_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^/\s:@?#]*:)[^/\s@?#]+(@)")

# (pattern, replacement): a group 1 is the label kept in front of the mask, so the reader sees what was removed.
_PATTERNS = [(re.compile(p), r) for p, r in [
    (r"(?i)\b((?:bearer|basic)\s+)[A-Za-z0-9._~+/=\-]{8,}", rf"\1{MASK}"),
    (r"(?i)\b((?:authorization|apikey|api-key|x-api-key|cookie)\s*[:=]\s*)[^\s,;\"']+", rf"\1{MASK}"),
    (_QUERY_PARAM.pattern, rf"\1{MASK}"),
    (r"(?i)(\"(?:token|apikey|api_key|access_token|refresh_token|password|secret|key|value)\"\s*:\s*\")[^\"]+",
     rf"\1{MASK}"),
    (r"\bsb_(?:publishable|secret)_[A-Za-z0-9_\-]+", MASK),
    (r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]*", MASK),  # JWT
    (r"\b[0-9a-fA-F]{24,}\b", MASK),
    (r"(?<![A-Za-z0-9_\-/\\.])[A-Za-z0-9_\-+/]{40,}={0,2}", MASK),  # long opaque token, not a path segment
]]


def redact(text: str, known: list[str]) -> str:
    """text with every known secret value (longest first is the caller's job) and every credential shape masked."""
    for v in known:
        if v:
            text = text.replace(v, MASK)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact_url(url) -> str:
    """A URL (or any text holding one, e.g. an HTTP request line) with keyed query values and user-info passwords
    masked. Parameter names, the path and other parameters are kept, so the result still says what was fetched."""
    if url is None:
        return url
    text = os.fspath(url) if isinstance(url, os.PathLike) else str(url)
    text = _USERINFO.sub(rf"\1{MASK}\2", text)
    return _QUERY_PARAM.sub(rf"\1{MASK}", text)
