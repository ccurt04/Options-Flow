"""
Flow signal layer.

Two worlds:
  * HISTORICAL PROXY (S1/S2) -- derivable from underlying OHLCV alone, so it can be
    backtested over 10y of cached data. Smart-money accumulation/distribution leaves a
    footprint on the tape: a volume surge that closes strongly in the trend direction.
  * LIVE (S3/S4) -- real unusual options activity from yfinance current chains. Cannot
    be backtested on free data, so it is an OVERLAY/confirmation for the live brief.

Everything here is pure-read; nothing writes to disk or to the swing project.
"""
from __future__ import annotations
from datetime import datetime, timezone

# ---- tunables (the backtest sweeps these) ----
VOL_SURGE = 1.8      # volume must be >= this * 20d average
CLV_HI = 0.60        # close-location-value: close in top 40% of range = buyers won
CLV_LO = 0.40        # close in bottom 40% = sellers won
MIN_THRUST = 0.015   # >= +1.5% close-to-close move in the signal direction
VOL_AVG_WIN = 20


def add_flow_features(df):
    """Add flow columns to an OHLCV DataFrame (in place on a loaded copy).
    Expects cols: open, high, low, close, volume, sma200. Adds:
      vol_avg, vol_ratio, clv, day_ret, gap."""
    df = df.copy()
    df["vol_avg"] = df["volume"].rolling(VOL_AVG_WIN, min_periods=5).mean()
    df["vol_ratio"] = df["volume"] / df["vol_avg"]
    rng = (df["high"] - df["low"]).replace(0, float("nan"))
    df["clv"] = (df["close"] - df["low"]) / rng
    df["clv"] = df["clv"].clip(0, 1).fillna(0.5)
    df["day_ret"] = df["close"].pct_change()
    df["gap"] = df["open"] / df["close"].shift(1) - 1.0
    return df


def flow_signal(df, i,
                vol_surge=VOL_SURGE, clv_hi=CLV_HI, clv_lo=CLV_LO,
                min_thrust=MIN_THRUST, allow_short=True):
    """Evaluate the historical flow proxy at integer row `i` of a feature-augmented df.

    Returns dict {dir: 'call'|'put'|None, score: float, ...} where score in ~[0,3]
    is a conviction weight (used for sizing). 'call' = accumulation footprint (long
    bias), 'put' = distribution footprint (short bias)."""
    if i < VOL_AVG_WIN or i >= len(df):
        return {"dir": None, "score": 0.0}
    row = df.iloc[i]
    vr = row["vol_ratio"]
    clv = row["clv"]
    dr = row["day_ret"]
    close = row["close"]
    sma200 = row["sma200"]
    if vr is None or vr != vr:  # NaN
        return {"dir": None, "score": 0.0}

    uptrend = close > sma200
    downtrend = close < sma200

    # S1 accumulation (long / buy calls)
    if uptrend and vr >= vol_surge and clv >= clv_hi and dr >= min_thrust:
        score = _score(vr, clv, dr, vol_surge)
        return {"dir": "call", "score": score, "vol_ratio": float(vr),
                "clv": float(clv), "day_ret": float(dr), "strat": "S1_accum"}

    # S2 distribution (short / buy puts)
    if allow_short and downtrend and vr >= vol_surge and clv <= clv_lo and dr <= -min_thrust:
        score = _score(vr, 1 - clv, -dr, vol_surge)
        return {"dir": "put", "score": score, "vol_ratio": float(vr),
                "clv": float(clv), "day_ret": float(dr), "strat": "S2_distrib"}

    return {"dir": None, "score": 0.0}


def _score(vr, clv_aligned, thrust, vol_surge):
    """Conviction score: heavier volume + stronger close + bigger thrust = higher."""
    vol_part = min(2.0, (vr - vol_surge) / vol_surge + 1.0)   # ~1 at threshold, up to 2
    clv_part = clv_aligned                                     # 0..1
    thrust_part = min(1.0, abs(thrust) / 0.05)                # caps at 5% move
    return round(vol_part + 0.5 * clv_part + 0.5 * thrust_part, 3)


# ----------------------------------------------------------------------------
# LIVE unusual options activity (S3) + C/P sentiment (S4) -- yfinance, EOD only
# ----------------------------------------------------------------------------

def live_flow(ticker, max_dte=21):
    """Snapshot unusual options activity from the current chain. Live overlay only
    (not backtestable on free data). Returns dict or {} on failure.

    Signals:
      cp_ratio   -- total call vol / put vol (S4 sentiment)
      vol_oi     -- chain call (or put) volume / open interest (S3: fresh positioning)
      heat       -- total option volume vs ... (only a single snapshot on free data,
                    so 'heat' is volume/OI based, not vs a historical average)
    """
    try:
        import yfinance as yf
    except Exception:
        return {}
    try:
        tk = yf.Ticker(ticker)
        exps = tk.options
        if not exps:
            return {}
        today = datetime.now(timezone.utc).date()
        targets = []
        for e in exps:
            d = datetime.strptime(e, "%Y-%m-%d").date()
            dte = (d - today).days
            if 0 < dte <= max_dte:
                targets.append(e)
        if not targets:
            targets = [exps[0]]

        cv = pv = c_oi = p_oi = 0.0
        for e in targets[:3]:
            ch = tk.option_chain(e)
            cv += float(ch.calls["volume"].fillna(0).sum())
            pv += float(ch.puts["volume"].fillna(0).sum())
            c_oi += float(ch.calls["openInterest"].fillna(0).sum())
            p_oi += float(ch.puts["openInterest"].fillna(0).sum())
        if cv + pv < 100:
            return {}
        cp = cv / max(pv, 1.0)
        call_vol_oi = cv / max(c_oi, 1.0)
        put_vol_oi = pv / max(p_oi, 1.0)
        sentiment = "bullish" if cp > 1.5 else ("bearish" if cp < 0.6 else "neutral")
        # fresh positioning when today's volume is large vs standing OI
        fresh_call = call_vol_oi > 0.5
        fresh_put = put_vol_oi > 0.5
        return {
            "cp_ratio": round(cp, 2),
            "call_vol_oi": round(call_vol_oi, 2),
            "put_vol_oi": round(put_vol_oi, 2),
            "sentiment": sentiment,
            "fresh_call": fresh_call,
            "fresh_put": fresh_put,
            "exp": targets[0],
        }
    except Exception:
        return {}


if __name__ == "__main__":
    import config
    data = config.load_underlying()
    # count historical signals across the universe to sanity-check frequency
    total = {"call": 0, "put": 0}
    for t in config.load_qualified():
        if t not in data:
            continue
        df = add_flow_features(data[t])
        for i in range(VOL_AVG_WIN, len(df)):
            sig = flow_signal(df, i)
            if sig["dir"]:
                total[sig["dir"]] += 1
    print("historical flow signals across universe (~10y):", total)
