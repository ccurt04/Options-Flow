"""
Schwab API OAuth2 helper.

Schwab uses 3-legged OAuth: you log in via browser ONCE, paste back the redirect URL,
and we exchange the code for an access token (30 min) + refresh token (7 days). After
that, get_access_token() auto-refreshes silently until the 7-day refresh token expires
(then you log in again).

ONE-TIME SETUP (you do this):
    python schwab_auth.py login
  -> prints a URL. Open it, log into Schwab, approve. Your browser lands on
     https://127.0.0.1/?code=...  (it will look like an error page — that's fine).
     Copy the FULL url from the address bar and paste it back when prompted.

Then everything else (gex.py --source schwab, schwab_data.py) just works.

Tokens are stored in options-flow/schwab_tokens.json (local only). Requires the app's
callback to be registered as https://127.0.0.1 in the Schwab developer portal.
"""
from __future__ import annotations
import sys, json, time, base64, urllib.parse
import requests
import config

AUTH_URL = "https://api.schwabapi.com/v1/oauth/authorize"
TOKEN_URL = "https://api.schwabapi.com/v1/oauth/token"


def _basic_auth_header():
    raw = f"{config.SCHWAB_CLIENT_ID}:{config.SCHWAB_CLIENT_SECRET}".encode()
    return "Basic " + base64.b64encode(raw).decode()


def authorize_url():
    qs = urllib.parse.urlencode({
        "client_id": config.SCHWAB_CLIENT_ID,
        "redirect_uri": config.SCHWAB_CALLBACK,
        "response_type": "code",
    })
    return f"{AUTH_URL}?{qs}"


def _save(tok):
    tok["_saved_at"] = time.time()
    config.SCHWAB_TOKENS_FILE.write_text(json.dumps(tok, indent=2))


def _load():
    if config.SCHWAB_TOKENS_FILE.exists():
        return json.loads(config.SCHWAB_TOKENS_FILE.read_text())
    return {}


def _post_token(data, what):
    resp = requests.post(TOKEN_URL,
        headers={"Authorization": _basic_auth_header(),
                 "Content-Type": "application/x-www-form-urlencoded"},
        data=data, timeout=30)
    if not resp.ok:
        # surface Schwab's ACTUAL error instead of a generic 400
        print(f"\n[FAIL] {what}: HTTP {resp.status_code}")
        print(f"       Schwab said: {resp.text}")
        print(f"       redirect_uri we sent: {config.SCHWAB_CALLBACK!r}")
        print(f"       client_id length: {len(config.SCHWAB_CLIENT_ID)}, "
              f"secret length: {len(config.SCHWAB_CLIENT_SECRET)}")
        resp.raise_for_status()
    return resp.json()


def exchange_code(redirected_url):
    """Extract ?code= from the pasted redirect URL and exchange it for tokens."""
    parsed = urllib.parse.urlparse(redirected_url.strip())
    code = urllib.parse.parse_qs(parsed.query).get("code", [None])[0]
    if not code:
        # sometimes users paste just the code
        code = redirected_url.strip()
    print(f"[info] extracted code: {code[:12]}...{code[-6:]} (len {len(code)})")
    tok = _post_token({"grant_type": "authorization_code", "code": code,
                       "redirect_uri": config.SCHWAB_CALLBACK}, "code exchange")
    _save(tok)
    return tok


def refresh():
    tok = _load()
    rt = tok.get("refresh_token")
    if not rt:
        raise RuntimeError("no refresh token — run `python schwab_auth.py login` first")
    resp = requests.post(TOKEN_URL,
        headers={"Authorization": _basic_auth_header(),
                 "Content-Type": "application/x-www-form-urlencoded"},
        data={"grant_type": "refresh_token", "refresh_token": rt}, timeout=30)
    resp.raise_for_status()
    new = resp.json()
    # Schwab returns a fresh refresh_token too; keep it
    _save(new)
    return new


def get_access_token():
    """Return a valid access token, refreshing if the 30-min one is stale."""
    tok = _load()
    if not tok:
        raise RuntimeError("not authenticated — run `python schwab_auth.py login`")
    age = time.time() - tok.get("_saved_at", 0)
    if age > 25 * 60:  # refresh before the 30-min expiry
        tok = refresh()
    return tok["access_token"]


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "login":
        print("1) Open this URL, log into Schwab, approve:\n")
        print("   " + authorize_url() + "\n")
        print("2) Your browser will redirect to https://127.0.0.1/?code=...")
        print("   (looks like a 'can't reach site' page — that's expected)")
        print("3) Copy the FULL address-bar URL and paste it here:\n")
        url = input("   redirect URL > ").strip()
        tok = exchange_code(url)
        print("\n[ok] authenticated. access+refresh tokens saved to schwab_tokens.json")
        print("     access token valid 30 min; auto-refreshes for 7 days.")
    elif cmd == "exchange":
        # non-interactive: paste the whole redirect URL (or just the code) as an arg.
        # python schwab_auth.py exchange "https://127.0.0.1/?code=...&session=..."
        if len(sys.argv) < 3:
            print('usage: python schwab_auth.py exchange "<redirect URL or code>"'); sys.exit(1)
        try:
            exchange_code(sys.argv[2])
            print("[ok] authenticated. tokens saved to schwab_tokens.json")
        except Exception as e:
            print(f"[fail] {e}")
            print("most common cause: the code expired (>30s) or was only partially copied.")
            print("re-run `python schwab_auth.py url`, approve, and exchange the new code fast.")
    elif cmd == "url":
        print(authorize_url())
    elif cmd == "refresh":
        refresh(); print("[ok] refreshed.")
    else:
        t = _load()
        if not t:
            print("not authenticated. run: python schwab_auth.py login")
        else:
            age = (time.time() - t.get("_saved_at", 0)) / 60
            print(f"authenticated. token saved {age:.0f} min ago "
                  f"({'fresh' if age < 25 else 'will refresh on next use'}).")
