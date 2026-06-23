"""
Schwab market-data adapter. Pulls the live option chain and returns it in the SAME tuple
format gex.py / strike_helper.py expect, so they become broker-grade by switching source.

Schwab's /marketdata/v1/chains returns per-contract delta, GAMMA, theta, vega, openInterest,
volatility (IV in %), bid, ask, daysToExpiration. We return (K, dte, call_iv, call_oi,
put_iv, put_oi) — IV (not gamma) so the GEX gamma-flip scan can recompute gamma at any spot.

For the intraday 1-2 DTE strategy, get_chain(dte_max=2) keeps only near-dated expiries.

Requires a one-time `python schwab_auth.py login`. Market-data API product must be approved
on the Schwab app (you have this).
"""
from __future__ import annotations
import requests
import config, schwab_auth

CHAINS_URL = "https://api.schwabapi.com/marketdata/v1/chains"


def _raw_chain(ticker, strike_count=120):
    token = schwab_auth.get_access_token()
    params = {"symbol": ticker.upper(), "contractType": "ALL",
              "includeUnderlyingQuote": "true", "strikeCount": strike_count,
              "range": "ALL"}
    r = requests.get(CHAINS_URL, headers={"Authorization": f"Bearer {token}"},
                     params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def _iter_contracts(exp_map):
    """callExpDateMap / putExpDateMap = { 'YYYY-MM-DD:dte': { 'strike': [contract] } }."""
    for _exp, strikes in (exp_map or {}).items():
        for _k, contracts in strikes.items():
            for c in contracts:
                yield c


def get_chain(ticker, dte_max=2, strike_count=120):
    """Return (spot, [(K, dte_days, call_iv, call_oi, put_iv, put_oi), ...]) for expiries
    within dte_max days. Matches gex.fetch_chain output exactly."""
    j = _raw_chain(ticker, strike_count)
    spot = float(j.get("underlyingPrice") or 0)
    rows = {}

    def add(c, is_call):
        dte = c.get("daysToExpiration")
        if dte is None or dte > dte_max:
            return
        K = float(c.get("strikePrice") or 0)
        iv = c.get("volatility")
        oi = c.get("openInterest") or 0
        if iv is None or iv < 0:   # Schwab uses -999 for missing
            iv = 0.0
        iv = iv / 100.0            # Schwab IV is a percent
        d = rows.setdefault(K, {"dte": max(0.5, dte), "civ": 0, "coi": 0, "piv": 0, "poi": 0})
        if is_call:
            d["civ"] = iv; d["coi"] += oi
        else:
            d["piv"] = iv; d["poi"] += oi

    for c in _iter_contracts(j.get("callExpDateMap")):
        add(c, True)
    for c in _iter_contracts(j.get("putExpDateMap")):
        add(c, False)

    out = [(K, v["dte"], v["civ"], v["coi"], v["piv"], v["poi"])
           for K, v in sorted(rows.items())]
    return spot, out


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    t = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
    dte = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    try:
        spot, chain = get_chain(t, dte_max=dte)
        print(f"{t}: spot {spot:.2f}, {len(chain)} strikes within {dte} DTE (Schwab live)")
        for row in chain[:5]:
            print("  ", row)
    except Exception as e:
        print(f"error: {e}")
        print("if this is an auth error, run: python schwab_auth.py login")
