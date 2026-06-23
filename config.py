"""
Config for the options-flow strategy. READ-ONLY toward the swing project.

- API keys come from the shared '..\\Investment API Keys.txt' (read-only).
- Underlying OHLC is loaded from the swing project's data_cache.pkl (read-only).
  We never write back to swing-screen.
- Any state THIS strategy needs is written under options-flow\\ only.
"""
from __future__ import annotations
from pathlib import Path
import json, re, pickle

ROOT = Path(__file__).parent                      # options-flow\
PARENT = ROOT.parent                              # AI Investment\
SWING = PARENT / "swing-screen"                   # read-only source of OHLC + caches
KEYS_FILE = PARENT / "Investment API Keys.txt"

# risk-free rate assumption (short-dated => minor; sweepable)
RISK_FREE = 0.04

# universe: reuse the swing qualified universe (read-only) if present
QUALIFIED_JSON = SWING / "qualified_universe.json"
ASYMMETRIC = ["MU", "NVDA", "META", "CRM", "TGT", "ADBE"]

# rough continuous dividend yields for the dividend-paying names in the universe
# (failure mode 4). Everything not listed is treated as q=0.
DIV_YIELD = {
    "AAPL": 0.005, "MSFT": 0.007, "AVGO": 0.012, "TXN": 0.027, "QCOM": 0.020,
    "XOM": 0.034, "CVX": 0.041, "ORCL": 0.011, "AMAT": 0.008, "KLAC": 0.008,
    "LRCX": 0.010, "ADBE": 0.0, "TGT": 0.030,
}


def _load_keys():
    out = {}
    if not KEYS_FILE.exists():
        return out
    for line in KEYS_FILE.read_text(errors="ignore").splitlines():
        m = re.match(r"^(.*?)\s*[:=]\s*(.+?)\s*$", line)
        if m:
            out[m.group(1).strip().lower()] = m.group(2).strip()
    return out


_KEYS = _load_keys()
FINNHUB_KEY = _KEYS.get("finnhub api key", "")
TELEGRAM_KEY = _KEYS.get("telegram http api key", "")
ALPHAVANTAGE_KEY = _KEYS.get("alpha vantage api", "")
# optional — only used for day-over-day OI change + cross-check (free tier, 5 req/day).
# add a line `FlashAlpha API: <key>` to Investment API Keys.txt to enable it.
FLASHALPHA_KEY = _KEYS.get("flashalpha api", "") or _KEYS.get("flashalpha api key", "")


def _schwab_creds():
    """Keys file stores these with quoted labels and a 'Secert' typo. Be tolerant."""
    cid = (_KEYS.get('"client id"') or _KEYS.get("client id") or "").strip().strip('"')
    sec = (_KEYS.get('"client secert"') or _KEYS.get('"client secret"')
           or _KEYS.get("client secert") or _KEYS.get("client secret") or "").strip().strip('"')
    return cid, sec


SCHWAB_CLIENT_ID, SCHWAB_CLIENT_SECRET = _schwab_creds()
# Schwab requires an HTTPS callback registered on the app. 127.0.0.1 is the usual local one.
SCHWAB_CALLBACK = "https://127.0.0.1"
SCHWAB_TOKENS_FILE = ROOT / "schwab_tokens.json"

# Telegram for THIS strategy — a separate bot from the swing one (own state file).
OPTIONS_TG_STATE = ROOT / "telegram_state.json"


def load_options_tg():
    if OPTIONS_TG_STATE.exists():
        return json.loads(OPTIONS_TG_STATE.read_text())
    return {}


def save_options_tg(d):
    OPTIONS_TG_STATE.write_text(json.dumps(d, indent=2))


def div_yield(ticker: str) -> float:
    return DIV_YIELD.get(ticker.upper(), 0.0)


def load_underlying(cache_name="data_cache.pkl"):
    """Load the swing project's cached OHLC dict {ticker: DataFrame}. READ-ONLY.
    DataFrame cols: date, open, high, low, close, volume, sma5, sma200, ret63,
    low5, rsi2 (integer-indexed)."""
    p = SWING / cache_name
    if not p.exists():
        raise FileNotFoundError(f"underlying cache not found: {p}")
    with open(p, "rb") as f:
        return pickle.load(f)


def load_qualified():
    """The 32 qualified tickers from the swing project (read-only). Falls back to a
    hardcoded list if the json is missing."""
    if QUALIFIED_JSON.exists():
        data = json.loads(QUALIFIED_JSON.read_text())
        if isinstance(data, dict):
            for key in ("qualified", "tickers", "names", "universe"):
                if key in data and isinstance(data[key], list):
                    return data[key]
            # dict of ticker->detail
            return list(data.keys())
        if isinstance(data, list):
            return data
    return ["AAPL", "ADBE", "AMAT", "AMD", "AMZN", "ASML", "AVGO", "CRDO", "CRM",
            "CVX", "FTNT", "GOOG", "GOOGL", "KLAC", "LRCX", "MDB", "META", "MRVL",
            "MSFT", "MU", "NOW", "NTNX", "NVDA", "OKTA", "ON", "ORCL", "QCOM",
            "TGT", "TXN", "VRT", "XOM", "ZS"]


if __name__ == "__main__":
    print("finnhub key present:", bool(FINNHUB_KEY))
    print("qualified:", load_qualified())
    d = load_underlying()
    print("underlying tickers:", len(d), "sample:", list(d)[:5])
    nvda = d["NVDA"]
    print("NVDA rows:", len(nvda), "last date:", nvda["date"].iloc[-1])
