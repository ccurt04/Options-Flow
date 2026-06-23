"""
Black-Scholes engine for the options-flow strategy.

Self-contained: uses math.erf for the normal CDF so there is NO scipy dependency.
Everything here works in *years* for time and *decimals* for rates/vol
(e.g. r=0.04, sigma=0.30, T=30/365).

This module is the VALIDATION engine: given an option we "bought" on a signal day,
we reprice it every forward day from the underlying's historical close, the
decaying time-to-expiry, and a volatility assumption. That lets us backtest an
options strategy from underlying OHLC alone (no historical option chains needed).
"""
from __future__ import annotations
import math

SQRT2 = math.sqrt(2.0)
SQRT2PI = math.sqrt(2.0 * math.pi)


def _norm_cdf(x: float) -> float:
    """Standard normal CDF via erf. ~1e-15 accurate, no scipy."""
    return 0.5 * (1.0 + math.erf(x / SQRT2))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / SQRT2PI


def d1_d2(S, K, T, r, sigma, q=0.0):
    """d1, d2 of Black-Scholes-Merton (q = continuous dividend yield)."""
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        return None, None
    vol_sqrt_t = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / vol_sqrt_t
    d2 = d1 - vol_sqrt_t
    return d1, d2


def price(S, K, T, r, sigma, kind="call", q=0.0) -> float:
    """Black-Scholes-Merton price of a European call/put.

    Handles the T<=0 (expiry) case by returning intrinsic value.
    """
    kind = kind.lower()
    if T <= 0 or sigma <= 0:
        # at/after expiry (or zero vol) -> intrinsic
        if kind == "call":
            return max(0.0, S - K)
        return max(0.0, K - S)
    d1, d2 = d1_d2(S, K, T, r, sigma, q)
    df_r = math.exp(-r * T)
    df_q = math.exp(-q * T)
    if kind == "call":
        return S * df_q * _norm_cdf(d1) - K * df_r * _norm_cdf(d2)
    return K * df_r * _norm_cdf(-d2) - S * df_q * _norm_cdf(-d1)


def delta(S, K, T, r, sigma, kind="call", q=0.0) -> float:
    if T <= 0 or sigma <= 0:
        # degenerate: 1/0 step
        if kind.lower() == "call":
            return 1.0 if S > K else 0.0
        return -1.0 if S < K else 0.0
    d1, _ = d1_d2(S, K, T, r, sigma, q)
    df_q = math.exp(-q * T)
    if kind.lower() == "call":
        return df_q * _norm_cdf(d1)
    return df_q * (_norm_cdf(d1) - 1.0)


def gamma(S, K, T, r, sigma, q=0.0) -> float:
    if T <= 0 or sigma <= 0:
        return 0.0
    d1, _ = d1_d2(S, K, T, r, sigma, q)
    df_q = math.exp(-q * T)
    return df_q * _norm_pdf(d1) / (S * sigma * math.sqrt(T))


def vega(S, K, T, r, sigma, q=0.0) -> float:
    """Vega per 1.00 (=100 vol points) change in sigma. /100 for per vol-point."""
    if T <= 0 or sigma <= 0:
        return 0.0
    d1, _ = d1_d2(S, K, T, r, sigma, q)
    df_q = math.exp(-q * T)
    return S * df_q * _norm_pdf(d1) * math.sqrt(T)


def theta(S, K, T, r, sigma, kind="call", q=0.0) -> float:
    """Theta per YEAR. Divide by 365 for per-calendar-day."""
    if T <= 0 or sigma <= 0:
        return 0.0
    d1, d2 = d1_d2(S, K, T, r, sigma, q)
    df_r = math.exp(-r * T)
    df_q = math.exp(-q * T)
    term1 = -(S * df_q * _norm_pdf(d1) * sigma) / (2.0 * math.sqrt(T))
    if kind.lower() == "call":
        return term1 - r * K * df_r * _norm_cdf(d2) + q * S * df_q * _norm_cdf(d1)
    return term1 + r * K * df_r * _norm_cdf(-d2) - q * S * df_q * _norm_cdf(-d1)


def implied_vol(target_price, S, K, T, r, kind="call", q=0.0,
                lo=1e-4, hi=5.0, tol=1e-6, max_iter=100):
    """Implied vol by bisection (robust, no scipy). Returns None if no solution
    (e.g. target below intrinsic). Bisection beats Newton here for reliability."""
    intrinsic = max(0.0, (S - K) if kind.lower() == "call" else (K - S))
    if target_price < intrinsic - 1e-8 or T <= 0:
        return None
    plo = price(S, K, T, r, lo, kind, q) - target_price
    phi = price(S, K, T, r, hi, kind, q) - target_price
    if plo * phi > 0:
        return None  # target outside achievable range
    for _ in range(max_iter):
        mid = 0.5 * (lo + hi)
        pm = price(S, K, T, r, mid, kind, q) - target_price
        if abs(pm) < tol:
            return mid
        if plo * pm < 0:
            hi = mid
        else:
            lo, plo = mid, pm
    return 0.5 * (lo + hi)


def strike_for_delta(S, T, r, sigma, target_delta, kind="call", q=0.0):
    """Find the strike whose option has approximately `target_delta`.
    Used to construct e.g. a 30-delta OTM call. target_delta in (0,1) magnitude.
    Bisection over strike."""
    td = abs(target_delta)
    if kind.lower() == "call":
        # call delta decreases as K rises; search K in [S*0.5, S*2.5]
        klo, khi = S * 0.4, S * 3.0
        f = lambda K: delta(S, K, T, r, sigma, "call", q) - td
    else:
        klo, khi = S * 0.4, S * 3.0
        f = lambda K: abs(delta(S, K, T, r, sigma, "put", q)) - td
    flo, fhi = f(klo), f(khi)
    if flo * fhi > 0:
        return S  # fall back to ATM
    for _ in range(60):
        mid = 0.5 * (klo + khi)
        fm = f(mid)
        if abs(fm) < 1e-4:
            return mid
        if flo * fm < 0:
            khi = mid
        else:
            klo, flo = mid, fm
    return 0.5 * (klo + khi)


if __name__ == "__main__":
    # sanity: ATM call, S=K=100, 30d, r=4%, vol=30%
    S = K = 100.0
    T = 30 / 365
    r = 0.04
    sig = 0.30
    c = price(S, K, T, r, sig, "call")
    p = price(S, K, T, r, sig, "put")
    print(f"ATM call={c:.4f} put={p:.4f}")
    print(f"call delta={delta(S,K,T,r,sig,'call'):.4f} "
          f"gamma={gamma(S,K,T,r,sig):.5f} "
          f"vega/pt={vega(S,K,T,r,sig)/100:.4f} "
          f"theta/day={theta(S,K,T,r,sig,'call')/365:.4f}")
    # put-call parity check: C - P = S*e^-qT - K*e^-rT
    lhs = c - p
    rhs = S - K * math.exp(-r * T)
    print(f"parity C-P={lhs:.6f} vs S-Ke^-rT={rhs:.6f} (match={abs(lhs-rhs)<1e-6})")
    # IV round-trip
    iv = implied_vol(c, S, K, T, r, "call")
    print(f"IV round-trip: input=0.30 recovered={iv:.6f}")
    # 30-delta call strike
    k30 = strike_for_delta(S, T, r, sig, 0.30, "call")
    print(f"30-delta call strike={k30:.2f} (delta={delta(S,k30,T,r,sig,'call'):.3f})")
