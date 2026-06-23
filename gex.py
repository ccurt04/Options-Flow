"""
Gamma Exposure (GEX) engine — the intraday regime filter for the minutes-hours strategy.

GEX is NOT provided by a broker; it is COMPUTED from the options chain (per-strike gamma x
open interest, with a dealer-sign convention). This module computes it from ANY chain source.
v1 pulls a FREE yfinance chain and computes gamma itself via bs.gamma (yfinance gives IV + OI
but not gamma). Swap `fetch_chain` for the Schwab/IBKR API later — the math is identical.

Dealer sign convention (standard "naive" SpotGamma-style assumption, stated honestly):
  assume dealers are LONG calls and SHORT puts -> call gamma ADDS to dealer GEX, put gamma
  SUBTRACTS. Real dealer positioning is unknowable without dealer data, so this is the
  industry-standard proxy, not ground truth.

Outputs that drive the strategy:
  - net GEX  (sign => regime: + = vol suppression/pin, - = vol amplification/trend)
  - gamma flip level (spot where total dealer gamma crosses zero)
  - call wall (max positive-gamma strike above spot) = resistance/magnet
  - put wall  (max negative-gamma strike below spot) = support/magnet
These pair with Bookmap: GEX gives the levels, Bookmap confirms real liquidity defends them.
"""
from __future__ import annotations
import sys, argparse
from datetime import datetime, timezone
import bs, config

R = config.RISK_FREE
MULT = 100  # option contract multiplier
NEUTRAL_BAND = 0.0020  # spot within 0.20% of gamma flip = transitional/unclear regime


def fetch_chain(ticker, source="yfinance", dte_max=2, max_expiries=4):
    """Return (spot, [(K, dte_days, call_iv, call_oi, put_iv, put_oi), ...]).
    source='schwab' uses the live broker chain (needs `python schwab_auth.py login`);
    source='yfinance' uses the free EOD-ish chain. Both filtered to <= dte_max days."""
    if source == "schwab":
        import schwab_data
        return schwab_data.get_chain(ticker, dte_max=dte_max)
    import yfinance as yf
    tk = yf.Ticker(ticker)
    spot = None
    fi = getattr(tk, "fast_info", None)
    if fi:
        spot = fi.get("last_price") or fi.get("lastPrice")
    if not spot:
        spot = float(tk.history(period="1d")["Close"].iloc[-1])
    spot = float(spot)
    exps = tk.options
    if not exps:
        return spot, []
    today = datetime.now(timezone.utc).date()
    rows = {}
    for e in exps[:max_expiries]:
        raw_dte = (datetime.strptime(e, "%Y-%m-%d").date() - today).days
        if raw_dte > dte_max:
            continue
        dte = max(0.5, raw_dte)
        ch = tk.option_chain(e)
        for _, c in ch.calls.iterrows():
            K = float(c["strike"])
            d = rows.setdefault(K, {"dte": dte, "civ": 0, "coi": 0, "piv": 0, "poi": 0})
            d["civ"] = float(c.get("impliedVolatility", 0) or 0)
            d["coi"] += float(c.get("openInterest", 0) or 0)
        for _, p in ch.puts.iterrows():
            K = float(p["strike"])
            d = rows.setdefault(K, {"dte": dte, "civ": 0, "coi": 0, "piv": 0, "poi": 0})
            d["piv"] = float(p.get("impliedVolatility", 0) or 0)
            d["poi"] += float(p.get("openInterest", 0) or 0)
    out = [(K, v["dte"], v["civ"], v["coi"], v["piv"], v["poi"])
           for K, v in sorted(rows.items())]
    return spot, out


def _dealer_gamma_at(spot_eval, chain, q):
    """Total dealer gamma $-exposure per 1% move, evaluated at a candidate spot.
    call gamma positive, put gamma negative (naive dealer convention)."""
    total = 0.0
    for K, dte, civ, coi, piv, poi in chain:
        T = dte / 365.0
        if civ > 0 and coi > 0:
            g = bs.gamma(spot_eval, K, T, R, civ, q)
            total += g * coi * MULT * spot_eval * spot_eval * 0.01
        if piv > 0 and poi > 0:
            g = bs.gamma(spot_eval, K, T, R, piv, q)
            total -= g * poi * MULT * spot_eval * spot_eval * 0.01
    return total


def compute(ticker, source="yfinance", dte_max=2):
    ticker = ticker.upper()
    q = config.div_yield(ticker)
    spot, chain = fetch_chain(ticker, source=source, dte_max=dte_max)
    if not chain:
        return None

    net_gex = _dealer_gamma_at(spot, chain, q)

    # per-strike gamma$ for walls (evaluated at current spot)
    strikes = []
    for K, dte, civ, coi, piv, poi in chain:
        T = dte / 365.0
        cg = bs.gamma(spot, K, T, R, civ, q) * coi * MULT * spot * spot * 0.01 if civ > 0 and coi > 0 else 0
        pg = bs.gamma(spot, K, T, R, piv, q) * poi * MULT * spot * spot * 0.01 if piv > 0 and poi > 0 else 0
        strikes.append((K, cg, pg))

    calls_above = [(K, cg) for K, cg, pg in strikes if K > spot and cg > 0]
    puts_below = [(K, pg) for K, cg, pg in strikes if K < spot and pg > 0]
    call_wall = max(calls_above, key=lambda x: x[1])[0] if calls_above else None
    put_wall = max(puts_below, key=lambda x: x[1])[0] if puts_below else None

    # gamma flip: scan spot grid for sign change of total dealer gamma
    lo, hi = spot * 0.85, spot * 1.15
    flip = None
    prev_s = lo
    prev_v = _dealer_gamma_at(lo, chain, q)
    steps = 60
    for i in range(1, steps + 1):
        s = lo + (hi - lo) * i / steps
        v = _dealer_gamma_at(s, chain, q)
        if prev_v == 0 or (prev_v < 0) != (v < 0):
            # linear interp of the zero crossing
            if v != prev_v:
                flip = prev_s + (s - prev_s) * (0 - prev_v) / (v - prev_v)
            else:
                flip = s
            break
        prev_s, prev_v = s, v

    # regime: NEUTRAL when spot sits right on the gamma flip (transition zone) — being
    # "barely positive" is not a clean pin. Distance from flip as % of spot is symbol-
    # agnostic (net GEX magnitude isn't comparable across SPY-billions vs MSFT-millions).
    flip_dist = abs(spot - flip) / spot if flip else None
    if flip_dist is not None and flip_dist < NEUTRAL_BAND:
        regime_class = "NEUTRAL"
        regime = (f"NEUTRAL (spot {flip_dist*100:.2f}% from flip — regime unclear, WAIT)")
    elif net_gex > 0:
        regime_class = "POSITIVE"
        regime = "POSITIVE (vol suppression / pin / sell-premium)"
    else:
        regime_class = "NEGATIVE"
        regime = "NEGATIVE (vol amplification / trend / don't sell premium)"
    return {
        "ticker": ticker, "spot": spot, "net_gex": net_gex, "regime": regime,
        "regime_class": regime_class, "positive": regime_class == "POSITIVE",
        "flip_dist_pct": (flip_dist * 100 if flip_dist is not None else None),
        "gamma_flip": flip, "call_wall": call_wall, "put_wall": put_wall,
        "n_strikes": len(chain), "q": q, "chain": chain,
    }


def _bn(x):
    return f"{x/1e9:+.2f}B" if abs(x) >= 1e9 else f"{x/1e6:+.0f}M"


def report(ticker, source="yfinance", dte_max=2):
    r = compute(ticker, source=source, dte_max=dte_max)
    if not r:
        print(f"{ticker}: no chain"); return
    print(f"\n=== {r['ticker']} GEX ===  spot {r['spot']:.2f}   "
          f"({r['n_strikes']} strikes, <={dte_max}DTE, {source})")
    print(f"  net dealer GEX : {_bn(r['net_gex'])} / 1% move")
    print(f"  regime         : {r['regime']}")
    fl = r['gamma_flip']
    print(f"  gamma flip     : {fl:.2f}" + (f"  (spot is {'ABOVE -> long gamma' if r['spot']>fl else 'BELOW -> short gamma'})" if fl else "  (none in +/-15%)"))
    print(f"  call wall      : {r['call_wall']}   (resistance/magnet)")
    print(f"  put wall       : {r['put_wall']}   (support/magnet)")
    print(f"  -> trade: in POSITIVE regime sell spreads toward the walls; "
          f"in NEGATIVE regime stand aside / go directional. Confirm the wall on Bookmap.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("tickers", nargs="*")
    ap.add_argument("--source", choices=["yfinance", "schwab"], default="yfinance")
    ap.add_argument("--dte", type=int, default=2, help="max DTE (intraday focus = 1-2)")
    a = ap.parse_args()
    tickers = a.tickers or ["SPY", "MSFT", "AAPL"]
    print(f"GEX engine  source={a.source}  dte<={a.dte}")
    if a.source == "yfinance":
        print("NOTE: free yfinance chain is laggy/EOD; SPY proxies /ES->SPX. "
              "Use --source schwab for live broker greeks.")
    for t in tickers:
        try:
            report(t, source=a.source, dte_max=a.dte)
        except Exception as e:
            print(f"{t}: error {e}")
