"""
Telegram notifier for the options-flow strategy (separate bot from the swing one).

One-time setup:
    1. Open Telegram, find your options bot, send it any message (e.g. "hi").
    2. python notify.py setup        # captures your chat_id from getUpdates
    3. python notify.py test         # sends a test message

Then the brief/monitor just call notify.send(text).
"""
from __future__ import annotations
import sys
import requests
import config

API = "https://api.telegram.org/bot{token}/{method}"


def _token():
    return config.load_options_tg().get("bot_token", "")


def _chat_id():
    return config.load_options_tg().get("chat_id")


def get_me():
    """Validate the bot token (no chat needed)."""
    t = _token()
    if not t:
        return None
    r = requests.get(API.format(token=t, method="getMe"), timeout=20)
    return r.json() if r.ok else None


def setup():
    """Capture chat_id from the most recent message sent TO the bot."""
    t = _token()
    if not t:
        print("no bot_token in telegram_state.json"); return
    r = requests.get(API.format(token=t, method="getUpdates"), timeout=20).json()
    results = r.get("result", [])
    if not results:
        print("No messages found. Open Telegram, message your options bot once, then re-run setup.")
        return
    chat_id = None
    for upd in reversed(results):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if chat.get("id"):
            chat_id = chat["id"]; break
    if not chat_id:
        print("Couldn't find a chat id in updates. Send the bot a direct message and retry.")
        return
    state = config.load_options_tg()
    state["chat_id"] = chat_id
    config.save_options_tg(state)
    print(f"[ok] captured chat_id={chat_id} -> saved to telegram_state.json")


def send(text):
    t, cid = _token(), _chat_id()
    if not t:
        print("[notify] no bot token"); return False
    if not cid:
        print("[notify] no chat_id — run: python notify.py setup"); return False
    r = requests.post(API.format(token=t, method="sendMessage"),
                      data={"chat_id": cid, "text": text}, timeout=20)
    if not r.ok:
        print(f"[notify] send failed {r.status_code}: {r.text[:200]}")
    return r.ok


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "setup":
        setup()
    elif cmd == "test":
        ok = send("✅ Options-flow bot connected. GEX brief + intraday monitor will arrive here.")
        print("sent" if ok else "failed (run setup first)")
    else:
        me = get_me()
        if me and me.get("ok"):
            print(f"bot ok: @{me['result'].get('username')}")
            print("chat_id:", _chat_id() or "NOT SET — run: python notify.py setup")
        else:
            print("bot token invalid or no network")
