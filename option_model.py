"""
Market-reality layer on top of the textbook `bs.py`.

This module is where every Black-Scholes failure mode gets corrected. Nothing in
the backtest should call bs.price() directly -- it should call model_price() /
quote() here so that skew, dividends, the American intrinsic floor, and bid-ask
frictions are always applied.

Failure modes addressed (see DESIGN.md section 1):
  1. Volatility smile/skew   -> iv_estimate() adds moneyness skew + DTE term tilt
  2. Fat tails / gaps        -> handled in the backtest (reprice off REAL paths);
                                here we add an IV bump for stress scenarios
  3. American early exercise -> model_price() floors at intrinsic
  4. Dividends               -> per-ticker continuous yield q passed through (BSM)
  5. Changing rates          -> r is an input (short-dated => minor)
  6. Frictions               -> quote()/apply_friction(): ask on entry, bid on exit,
                                spread scaled by moneyness & DTE, + commission
"""
from __future__ import annotations
import math
import bs

TRADING_DAYS = 252


# ----------------------------------------------------------------------------
# Volatility: realized-vol base + smile/skew + term structure  (failure mode 1)
# ----------------------------------------------------------------------------

def realized_vol(closes, window=20):
    """Annualized close-to-close realized vol from the last `window` returns.
    `closes` = sequence of prices (oldest..newest). Returns a decimal, e.g. 0.32."""
    n = len(closes)
    if n < 3:
        return 0.30  # fallback
    w = min(window, n - 1)
    rets = []
    for i in range(n - w, n):
        p0, p1 = closes[i - 1], closes[i]
        if p0 > 0 and p1 > 0:
            rets.append(math.log(p1 / p0))
    if len(rets) < 2:
        return 0.30
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var * TRADING_DAYS)


def iv_estimate(rv, S, K, dte_days, kind="call",
                iv_markup=1.20, skew_per_10pct=0.04, term_floor_dte=30):
    """Estimate an implied vol surface point from realized vol.

    Corrects failure mode 1 (no flat sigma):
      - base IV = realized vol * iv_markup   (IV is structurally above RV)
      - skew: OTM puts (low strikes) and far OTM get a vol bump. Equity skew is
        downward-sloping in strike -> lower strikes carry higher IV. We add
        `skew_per_10pct` of vol per 10% that the strike sits below spot, and a
        smaller convex bump for far-OTM calls (the smile's right wing).
      - term structure: short-dated options carry higher IV (event premium); add a
        mild bump as dte shrinks below term_floor_dte.

    Coarse but transparent. The backtest sweeps iv_markup/skew to test robustness.
    """
    base = max(0.05, rv * iv_markup)
    moneyness = (K - S) / S  # negative = strike below spot
    # downward skew: strikes below spot get higher IV
    skew = -skew_per_10pct * (moneyness / 0.10)
    # right-wing smile: far OTM calls also bump up a little (convexity)
    if moneyness > 0.05:
        skew += 0.5 * skew_per_10pct * ((moneyness - 0.05) / 0.10)
    iv = base + skew
    # term-structure bump for short-dated
    if dte_days < term_floor_dte:
        iv *= 1.0 + 0.15 * (term_floor_dte - dte_days) / term_floor_dte
    return max(0.05, iv)


# ----------------------------------------------------------------------------
# Pricing with American floor + dividends  (failure modes 3 & 4)
# ----------------------------------------------------------------------------

def intrinsic(S, K, kind):
    return max(0.0, (S - K) if kind.lower() == "call" else (K - S))


def model_price(S, K, T_years, r, sigma, kind="call", q=0.0):
    """BSM price floored at intrinsic value (American lower bound, failure mode 3),
    with continuous dividend yield q (failure mode 4)."""
    p = bs.price(S, K, T_years, r, sigma, kind, q)
    return max(p, intrinsic(S, K, kind))


# ----------------------------------------------------------------------------
# Frictions: bid-ask + commission  (failure mode 6 -- the big one)
# ----------------------------------------------------------------------------

def spread_fraction(S, K, dte_days, base=0.06, max_frac=0.35):
    """Estimate the bid-ask spread as a fraction of mid.

    Spreads widen for: far-OTM strikes, very short DTE, and low absolute premium.
    Mega-cap names (this universe) are the tightest, so `base`=6% of mid is already
    optimistic for retail. Returns a fraction in [0.01, max_frac]."""
    moneyness = abs((K - S) / S)
    frac = base
    frac += 0.20 * moneyness            # OTM wings are wider
    if dte_days < 14:
        frac += 0.04                    # near-dated widens
    return min(max_frac, max(0.01, frac))


def quote(S, K, T_years, r, sigma, kind="call", q=0.0, dte_days=None,
          spread_base=0.06):
    """Return (bid, ask, mid) for one contract's *per-share* premium, frictions in.
    Use ask to BUY, bid to SELL."""
    mid = model_price(S, K, T_years, r, sigma, kind, q)
    if dte_days is None:
        dte_days = T_years * 365.0
    sf = spread_fraction(S, K, dte_days, base=spread_base)
    half = 0.5 * sf * mid
    bid = max(0.0, mid - half)
    ask = mid + half
    return bid, ask, mid


def fill_cost(ask_or_bid_per_share, contracts=1, commission_per_contract=0.65,
              side="buy"):
    """Total cash for a fill including commission. Each contract = 100 shares.
    side='buy' -> you PAY (positive cash out). side='sell' -> you RECEIVE."""
    notional = ask_or_bid_per_share * 100 * contracts
    commission = commission_per_contract * contracts
    if side == "buy":
        return notional + commission
    return notional - commission


# ----------------------------------------------------------------------------
# Event / gap IV behaviour  (failure mode 2 support)
# ----------------------------------------------------------------------------

def event_iv_bump(base_iv, days_to_event, pre_event_bump=0.35, decay_days=10):
    """IV runs UP into a known event (earnings) and CRUSHES after. We use this to
    (a) avoid buying long premium pre-event, and (b) model the crush if a position
    is held through one. `days_to_event` can be negative (post-event)."""
    if days_to_event is None:
        return base_iv
    if days_to_event >= 0:
        if days_to_event <= decay_days:
            # IV inflated more as the event approaches
            return base_iv * (1.0 + pre_event_bump * (1 - days_to_event / decay_days))
        return base_iv
    # post-event: immediate crush back toward (below) base
    return base_iv * 0.80


if __name__ == "__main__":
    S = 100.0
    closes = [100 + 2 * math.sin(i / 3) for i in range(40)]
    rv = realized_vol(closes)
    print(f"realized_vol={rv:.3f}")
    for K in (90, 100, 110):
        iv = iv_estimate(rv, S, K, 30, "call")
        bid, ask, mid = quote(S, K, 30 / 365, 0.04, iv, "call", dte_days=30)
        print(f"K={K}: iv={iv:.3f} mid={mid:.3f} bid={bid:.3f} ask={ask:.3f} "
              f"spread={(ask-bid)/mid*100:.1f}% of mid")
    # American floor check: deep ITM put, European BS can dip below intrinsic
    Kp = 150
    eu = bs.price(S, Kp, 1.0, 0.08, 0.20, "put")
    am = model_price(S, Kp, 1.0, 0.08, 0.20, "put")
    print(f"deep-ITM put: European={eu:.3f} intrinsic={Kp-S:.1f} "
          f"American-floored={am:.3f} (floored={am>=Kp-S})")
