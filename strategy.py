"""
Strategy layer: turn a flow signal into an actual options trade.

Three jobs (DESIGN.md section 2):
  R1 IV-regime   -- is premium cheap or rich right now? (realized-vol percentile)
  R2 earnings    -- block naked long premium into earnings (IV-crush landmine)
  T1/T2 structure-- LOW IV  -> long single option (max convexity)
                    HIGH IV -> debit vertical spread (cut vega/theta)

This is where the multiple flow edges are PAIRED: the flow signal gives direction +
conviction, R1 picks the cheapest structure, R2 keeps us off the earnings landmine.
"""
from __future__ import annotations
from datetime import datetime
import json
import bs
import option_model as om
import config

# structure params
TARGET_DTE = 35           # buy ~35 DTE
LONG_DELTA = 0.40         # long leg ~40-delta (slightly OTM, good convexity/cost)
SHORT_DELTA = 0.20        # short leg of a debit spread ~20-delta
EARNINGS_BLOCK_DAYS = 5   # no new long premium within this many days of earnings
IV_LOW_PCTL = 0.40        # below this realized-vol percentile => "LOW" regime
IV_HIGH_PCTL = 0.70       # above this => "HIGH" regime

_EARNINGS = None


def _load_earnings():
    global _EARNINGS
    if _EARNINGS is None:
        p = config.SWING / "earnings_cache.json"
        _EARNINGS = json.loads(p.read_text()) if p.exists() else {}
    return _EARNINGS


def days_to_earnings(ticker, on_date):
    """Signed days from on_date to the nearest FUTURE earnings date. None if unknown.
    on_date = datetime/Timestamp. Positive = earnings ahead."""
    ev = _load_earnings().get(ticker.upper())
    if not ev:
        return None
    if hasattr(on_date, "date"):
        on_date = on_date.date()
    best = None
    for s in ev:
        try:
            d = datetime.strptime(s, "%Y-%m-%d").date()
        except ValueError:
            continue
        delta = (d - on_date).days
        if delta >= 0 and (best is None or delta < best):
            best = delta
    return best


def iv_regime(rv, rv_history):
    """R1: classify current realized vol vs its own trailing distribution.
    rv_history = list of prior rv values. Returns ('LOW'|'MID'|'HIGH', percentile)."""
    if not rv_history:
        return "MID", 0.5
    below = sum(1 for x in rv_history if x <= rv)
    pctl = below / len(rv_history)
    if pctl <= IV_LOW_PCTL:
        return "LOW", pctl
    if pctl >= IV_HIGH_PCTL:
        return "HIGH", pctl
    return "MID", pctl


def build_trade(S, direction, rv, regime, r=config.RISK_FREE, q=0.0,
                dte=TARGET_DTE, iv_markup=1.20, skew=0.04, spread_base=0.06):
    """Construct the option position for a signal.

    Returns dict describing legs. LOW IV -> single long option (T1).
    HIGH/MID IV -> debit vertical spread (T2): buy ~40Δ, sell ~20Δ further OTM.
    All prices via option_model (skew + American floor + dividends + frictions).
    """
    kind = "call" if direction == "call" else "put"
    T = dte / 365.0

    # representative IV at the money for delta-strike solving
    atm_iv = om.iv_estimate(rv, S, S, dte, kind, iv_markup, skew)

    # long leg strike at LONG_DELTA
    k_long = bs.strike_for_delta(S, T, r, atm_iv, LONG_DELTA, kind, q)
    iv_long = om.iv_estimate(rv, S, k_long, dte, kind, iv_markup, skew)
    bid_l, ask_l, mid_l = om.quote(S, k_long, T, r, iv_long, kind, q, dte, spread_base)

    if regime == "LOW":
        # T1: single long option, pay the ask
        debit = om.fill_cost(ask_l, 1, side="buy") / 100.0  # per-share debit incl comm
        return {
            "structure": "long_" + kind, "kind": kind, "dte": dte,
            "k_long": k_long, "k_short": None,
            "entry_debit": debit,                 # per-share (×100 = cash/contract)
            "max_loss": debit, "max_gain": None,  # long option: unbounded upside
            "iv_long": iv_long, "regime": regime,
        }

    # T2: debit vertical spread -- buy long leg, sell a further-OTM short leg
    k_short = bs.strike_for_delta(S, T, r, atm_iv, SHORT_DELTA, kind, q)
    # ensure short strike is further OTM than long
    if kind == "call" and k_short <= k_long:
        k_short = k_long * 1.05
    if kind == "put" and k_short >= k_long:
        k_short = k_long * 0.95
    iv_short = om.iv_estimate(rv, S, k_short, dte, kind, iv_markup, skew)
    bid_s, ask_s, mid_s = om.quote(S, k_short, T, r, iv_short, kind, q, dte, spread_base)

    # buy long at ask, sell short at bid
    debit = (om.fill_cost(ask_l, 1, side="buy") - om.fill_cost(bid_s, 1, side="sell")) / 100.0
    width = abs(k_short - k_long)
    return {
        "structure": "debit_spread_" + kind, "kind": kind, "dte": dte,
        "k_long": k_long, "k_short": k_short,
        "entry_debit": debit,
        "max_loss": debit, "max_gain": width - debit,
        "iv_long": iv_long, "iv_short": iv_short, "regime": regime,
    }


def value_position(trade, S, days_held, rv, r=config.RISK_FREE, q=0.0,
                   iv_markup=1.20, skew=0.04, spread_base=0.06):
    """Mark-to-market the position `days_held` days after entry at underlying S.
    Returns the per-share value you'd RECEIVE to close (sell long at bid, buy back
    short at ask). Frictions applied on the exit too."""
    dte_left = max(0, trade["dte"] - days_held)
    T = dte_left / 365.0
    kind = trade["kind"]

    iv_l = om.iv_estimate(rv, S, trade["k_long"], dte_left, kind, iv_markup, skew)
    bid_l, ask_l, mid_l = om.quote(S, trade["k_long"], T, r, iv_l, kind, q,
                                   dte_left, spread_base)
    proceeds = om.fill_cost(bid_l, 1, side="sell") / 100.0  # sell long at bid

    if trade["k_short"] is not None:
        iv_s = om.iv_estimate(rv, S, trade["k_short"], dte_left, kind, iv_markup, skew)
        bid_s, ask_s, mid_s = om.quote(S, trade["k_short"], T, r, iv_s, kind, q,
                                       dte_left, spread_base)
        proceeds -= om.fill_cost(ask_s, 1, side="buy") / 100.0  # buy back short at ask
    return proceeds


if __name__ == "__main__":
    S, rv = 100.0, 0.35
    for regime in ("LOW", "HIGH"):
        tr = build_trade(S, "call", rv, regime)
        print(regime, tr["structure"],
              f"K_long={tr['k_long']:.1f}",
              f"K_short={tr['k_short'] if tr['k_short'] is None else round(tr['k_short'],1)}",
              f"debit={tr['entry_debit']:.3f} max_loss={tr['max_loss']:.3f}",
              f"max_gain={tr['max_gain']}")
        # value it after a +5% move, 10 days later
        v = value_position(tr, S * 1.05, 10, rv)
        print(f"   after +5%/10d: close value={v:.3f}  P&L/sh={v-tr['entry_debit']:.3f}")
    print("days_to_earnings NVDA 2026-05-20:",
          days_to_earnings("NVDA", datetime(2026, 5, 20)))
