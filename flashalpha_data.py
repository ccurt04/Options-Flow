"""
FlashAlpha free-tier adapter.

Used ONLY for the one thing the Schwab/yfinance chain doesn't give cheaply: the
DAY-OVER-DAY open-interest change per strike (what shifted overnight), plus an
independent cross-check on the levels. The absolute GEX levels still come from the
Schwab/yfinance chain via gex.py — this is a bolt-on, not the primary source.

Free tier: single expiration, equities/ETFs (we use QQQ as the NQ proxy), 5 req/day.
  endpoint : GET https://lab.flashalpha.com/v1/exposure/gex/{symbol}?expiration=YYYY-MM-DD
  auth     : header  X-Api-Key: <key>
  enable   : add a line  `FlashAlpha API: <key>`  to ../Investment API Keys.txt

Everything degrades gracefully: no key / quota hit / schema change -> returns {} and
the levels still print from the chain. Field names are matched defensively because the
free docs don't pin them down exactly.
"""
from __future__ import annotations
import config

BASE = "https://lab.flashalpha.com/v1/exposure/gex"


def available() -> bool:
    return bool(getattr(config, "FLASHALPHA_KEY", ""))


def _f(row, *names, default=0.0):
    """First present, numeric-ish field among `names`."""
    for n in names:
        v = row.get(n)
        if v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
    return default


def dod_oi_change(symbol="QQQ", expiration=None):
    """Return {strike(float): net_oi_change(float)} where net = call_oi_chg - put_oi_chg,
    or {} if FlashAlpha is unavailable/over quota. A positive number = calls were added
    faster than puts at that strike overnight (bullish positioning shift)."""
    if not available():
        return {}
    try:
        import requests
        params = {"expiration": expiration} if expiration else {}
        r = requests.get(f"{BASE}/{symbol.upper()}",
                         headers={"X-Api-Key": config.FLASHALPHA_KEY},
                         params=params, timeout=20)
        r.raise_for_status()
        j = r.json()
    except Exception as e:
        print(f"[flashalpha] skipped ({e})")
        return {}
    rows = j.get("strikes") or j.get("data") or j.get("gex") or j.get("per_strike") or []
    out = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        K = _f(row, "strike", "strike_price", "strikePrice", default=None) \
            if row.get("strike") is not None or row.get("strike_price") is not None \
            or row.get("strikePrice") is not None else None
        if K is None:
            continue
        cc = _f(row, "call_oi_change", "call_oi_chg", "callOiChange", "call_oi_dod")
        pc = _f(row, "put_oi_change", "put_oi_chg", "putOiChange", "put_oi_dod")
        out[float(K)] = cc - pc
    return out


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    if not available():
        print("FlashAlpha key not set. Add `FlashAlpha API: <key>` to "
              "Investment API Keys.txt to enable day-over-day OI change.")
    else:
        d = dod_oi_change("QQQ")
        print(f"got {len(d)} strikes with DoD OI change")
        for K in sorted(d)[:10]:
            print(f"  {K:>8.1f}  net OI chg {d[K]:+,.0f}")
