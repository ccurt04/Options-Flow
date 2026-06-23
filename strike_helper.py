"""
Strike helper: turn "underlying price + the level you see holding on Bookmap" into a
concrete defined-risk credit spread (strikes, credit, max loss, reward/risk, win prob).

Free data. Tries the LIVE option chain (yfinance: real bid/ask/IV) and falls back to the
Black-Scholes model in this folder if the chain is unavailable. Read-only.

Usage:
    python strike_helper.py NVDA --side put  --level 132     # bull put spread below 132
    python strike_helper.py AAPL --side call --level 215     # bear call spread above 215
    python strike_helper.py MSFT --side put  --level 470 --width 5 --dte 35

The --level is the price you read on Bookmap as the absorbing wall / held level. The short
strike is anchored just beyond it so the wall is your cushion.
"""
from __future__ import annotations
import sys, argparse, math
from datetime import datetime, timezone
import bs, config
import option_model as om


def _live_chain(ticker, dte_target):
    """Return (S, expiry, calls_df, puts_df, dte_actual) from yfinance, or None."""
    try:
        import yfinance as yf
    except Exception:
        return None
    try:
        tk = yf.Ticker(ticker)
        S = None
        fi = getattr(tk, "fast_info", None)
        if fi:
            S = fi.get("last_price") or fi.get("lastPrice")
        if not S:
            S = float(tk.history(period="1d")["Close"].iloc[-1])
        exps = tk.options
        if not exps:
            return None
        today = datetime.now(timezone.utc).date()
        best, best_gap = None, 1e9
        for e in exps:
            d = datetime.strptime(e, "%Y-%m-%d").date()
            dte = (d - today).days
            if dte > 5 and abs(dte - dte_target) < best_gap:
                best, best_gap, best_dte = e, abs(dte - dte_target), dte
        if best is None:
            return None
        ch = tk.option_chain(best)
        return float(S), best, ch.calls, ch.puts, best_dte
    except Exception:
        return None


def _mid(row):
    b, a = row.get("bid", 0) or 0, row.get("ask", 0) or 0
    if b > 0 and a > 0:
        return 0.5 * (b + a)
    return row.get("lastPrice", 0) or 0


def _nearest(df, strike):
    df = df.copy()
    df["d"] = (df["strike"] - strike).abs()
    return df.sort_values("d").iloc[0]


def suggest(ticker, side, level, width=None, dte=35, r=config.RISK_FREE):
    ticker = ticker.upper()
    q = config.div_yield(ticker)
    live = _live_chain(ticker, dte)

    print(f"\n=== {ticker}  {side.upper()} credit spread  (anchor level {level}) ===")
    if live:
        S, expiry, calls, puts, dte_act = live
        src = f"LIVE chain {expiry} ({dte_act} DTE)"
    else:
        # model fallback: need a price + a vol; pull last close from cache
        data = config.load_underlying()
        if ticker not in data:
            print("  no live chain and not in cache — give a price via --price"); return
        df = data[ticker]
        S = float(df["close"].iloc[-1])
        closes = df["close"].iloc[-21:].tolist()
        rv = om.realized_vol(closes)
        dte_act = dte
        src = f"MODEL (no live chain) rv={rv:.2f}"
    print(f"  underlying ~{S:.2f}   source: {src}")

    if width is None:
        width = round(max(1.0, S * 0.03), 0)  # ~3% of price default width

    # choose short strike anchored at the Bookmap level (just beyond it)
    if side == "put":
        short_strike = min(level, S)              # short put at/below the held support
        long_strike = short_strike - width
        kind = "put"
    else:
        short_strike = max(level, S)              # short call at/above held resistance
        long_strike = short_strike + width
        kind = "call"

    if live:
        df = puts if kind == "put" else calls
        srow = _nearest(df, short_strike)
        short_strike = float(srow["strike"])
        # long leg: nearest real strike to the width target, strictly beyond the short
        if kind == "put":
            cand = df[df["strike"] < short_strike]
            lrow = _nearest(cand, short_strike - width) if len(cand) else srow
        else:
            cand = df[df["strike"] > short_strike]
            lrow = _nearest(cand, short_strike + width) if len(cand) else srow
        long_strike = float(lrow["strike"])
        if long_strike == short_strike:
            print("  chain too thin at this level to form a spread — try a different "
                  "--level near the price or a wider --width"); return
        # credit = sell short@bid, buy long@ask (cross the spread realistically)
        credit = (srow.get("bid", 0) or _mid(srow)) - (lrow.get("ask", 0) or _mid(lrow))
        iv_s = float(srow.get("impliedVolatility", 0) or 0)
        T = dte_act / 365.0
        dlt = abs(bs.delta(S, short_strike, T, r, max(iv_s, 0.05), kind, q)) if iv_s else None
    else:
        T = dte_act / 365.0
        iv_s = om.iv_estimate(rv, S, short_strike, dte_act, kind)
        iv_l = om.iv_estimate(rv, S, long_strike, dte_act, kind)
        b_s, a_s, _ = om.quote(S, short_strike, T, r, iv_s, kind, q, dte_act)
        b_l, a_l, _ = om.quote(S, long_strike, T, r, iv_l, kind, q, dte_act)
        credit = b_s - a_l
        dlt = abs(bs.delta(S, short_strike, T, r, iv_s, kind, q))

    width_act = abs(short_strike - long_strike)
    max_loss = width_act - credit
    if max_loss <= 0:
        print("  spread too narrow / no credit — widen --width"); return
    rr = credit / max_loss
    win_prob = (1 - dlt) if dlt is not None else None

    print(f"  SELL {kind} {short_strike:g}   BUY {kind} {long_strike:g}   (width {width_act:g})")
    print(f"  credit   ≈ ${credit:,.2f} / share  (${credit*100:,.0f} per contract)")
    print(f"  max loss ≈ ${max_loss:,.2f} / share  (${max_loss*100:,.0f} per contract)")
    print(f"  reward/risk = {rr:.2f}   {'OK (>=0.33)' if rr >= 0.33 else 'WEAK (<0.33)'}")
    if win_prob is not None:
        print(f"  short delta ≈ {dlt:.2f}  ->  modeled win prob ≈ {win_prob*100:.0f}%")
    print(f"  manage: take profit 50% (${credit*0.5*100:,.0f}); "
          f"exit if Bookmap level {level} is SWEPT; time-exit 21 DTE; "
          f"NO hold through earnings.")
    # sizing hint
    print(f"  sizing: contracts = floor(account_risk$ / {max_loss*100:,.0f}). "
          f"Keep total defined-risk <= 5-10% of account.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("ticker")
    ap.add_argument("--side", choices=["put", "call"], required=True)
    ap.add_argument("--level", type=float, required=True,
                    help="the absorbing/held level you see on Bookmap")
    ap.add_argument("--width", type=float, default=None)
    ap.add_argument("--dte", type=int, default=35)
    a = ap.parse_args()
    suggest(a.ticker, a.side, a.level, a.width, a.dte)
