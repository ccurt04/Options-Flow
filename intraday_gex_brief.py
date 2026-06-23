"""
Intraday GEX brief — the one command to run each morning (and intraday) for the
minutes-hours strategy.

For MSFT / AAPL / SPY(/ES proxy) it pulls live GEX (Schwab if authenticated, else free
yfinance), classifies the dealer-gamma regime, prints the gamma flip + call/put walls, and
for SELLABLE (positive-gamma) names suggests a 1-2 DTE defined-risk credit spread anchored
to a wall — the level you then CONFIRM on Bookmap before entering.

Workflow each session:
    python intraday_gex_brief.py                 # console, free data
    python intraday_gex_brief.py --source schwab # live broker greeks (after login)
    python intraday_gex_brief.py --telegram      # also push to your phone

Rules baked in (from the GEX logic):
  POSITIVE GEX (spot > gamma flip) -> vol suppression / pin -> SELL premium toward walls.
  NEGATIVE GEX (spot < gamma flip) -> vol amplification / trend -> STAND ASIDE / directional.
  Never sell premium into that name's earnings. SPY has none; MSFT/AAPL do.
"""
from __future__ import annotations
import sys, argparse
from datetime import datetime
import bs, config, gex
import option_model as om
import strategy

SYMBOLS = ["SPY", "MSFT", "AAPL"]   # SPY = free proxy for /ES->SPX
DEFAULT_WIDTH_PCT = 0.01            # spread width ~1% of spot for short-dated names
R = config.RISK_FREE


def _put_iv_at(chain, K):
    best = None
    for k, dte, civ, coi, piv, poi in chain:
        if piv > 0:
            if best is None or abs(k - K) < abs(best[0] - K):
                best = (k, piv, dte)
    return best  # (strike, iv, dte) or None


def _call_iv_at(chain, K):
    best = None
    for k, dte, civ, coi, piv, poi in chain:
        if civ > 0:
            if best is None or abs(k - K) < abs(best[0] - K):
                best = (k, civ, dte)
    return best


def suggest_spread(g, side):
    """Build a 1-2 DTE credit spread anchored to the relevant GEX wall, modeled from the
    chain we already pulled. side='put' -> bull put under put wall; 'call' -> bear call
    over call wall. Returns a printable string or None."""
    spot, chain, q = g["spot"], g["chain"], g["q"]
    width = max(1.0, round(spot * DEFAULT_WIDTH_PCT))
    if side == "put":
        anchor = g["put_wall"] or spot * 0.99
        iv = _put_iv_at(chain, anchor)
        if not iv:
            return None
        short_K = iv[0]
        long_K = short_K - width
        siv, dte = iv[1], iv[2]
        liv = (_put_iv_at(chain, long_K) or (long_K, siv, dte))[1]
        kind = "put"
    else:
        anchor = g["call_wall"] or spot * 1.01
        iv = _call_iv_at(chain, anchor)
        if not iv:
            return None
        short_K = iv[0]
        long_K = short_K + width
        siv, dte = iv[1], iv[2]
        liv = (_call_iv_at(chain, long_K) or (long_K, siv, dte))[1]
        kind = "call"

    T = dte / 365.0
    b_s, a_s, _ = om.quote(spot, short_K, T, R, siv, kind, q, dte)
    b_l, a_l, _ = om.quote(spot, long_K, T, R, liv, kind, q, dte)
    credit = b_s - a_l
    width_act = abs(short_K - long_K)
    max_loss = width_act - credit
    if max_loss <= 0 or credit <= 0:
        return None
    dlt = abs(bs.delta(spot, short_K, T, R, siv, kind, q))
    win = (1 - dlt) * 100
    rr = credit / max_loss
    tag = "bull put" if kind == "put" else "bear call"
    return (f"      {tag}: SELL {kind} {short_K:g} / BUY {kind} {long_K:g}  "
            f"credit ${credit:.2f} (${credit*100:.0f})  maxloss ${max_loss:.2f}  "
            f"R/R {rr:.2f}  ~{win:.0f}% win\n"
            f"        -> confirm wall {short_K:g} absorbing on Bookmap, then: "
            f"python strike_helper.py {g['ticker']} --side {kind} --level {short_K:g}")


def earnings_flag(ticker):
    try:
        de = strategy.days_to_earnings(ticker, datetime.now())
    except Exception:
        de = None
    if de is not None and de <= 3:
        return f"  ⚠️ EARNINGS in {de}d — DO NOT sell premium"
    return ""


def build_brief(source="yfinance", dte_max=2):
    lines = []
    hdr = (f"INTRADAY GEX BRIEF  {datetime.now():%Y-%m-%d %H:%M}  "
           f"(source={source}, ≤{dte_max}DTE)")
    lines.append(hdr)
    lines.append("=" * len(hdr))
    sellable = 0
    for t in SYMBOLS:
        try:
            g = gex.compute(t, source=source, dte_max=dte_max)
        except Exception as e:
            lines.append(f"\n{t}: ERROR {e}")
            continue
        if not g:
            lines.append(f"\n{t}: no chain ≤{dte_max}DTE")
            continue
        flip = g["gamma_flip"]
        rc = g["regime_class"]
        side_of_flip = ("ABOVE flip → long-gamma" if flip and g["spot"] > flip
                        else "BELOW flip → short-gamma" if flip else "flip n/a")
        emoji = {"POSITIVE": "🟢", "NEUTRAL": "🟡", "NEGATIVE": "🔴"}[rc]
        lines.append(f"\n{emoji} {t}  spot {g['spot']:.2f}  net GEX {gex._bn(g['net_gex'])}"
                     f"  ({side_of_flip})")
        lines.append(f"   flip {flip:.2f}   put wall {g['put_wall']}   "
                     f"call wall {g['call_wall']}" if flip else
                     f"   put wall {g['put_wall']}   call wall {g['call_wall']}")
        ef = earnings_flag(t)
        if rc == "POSITIVE":
            sellable += 1
            lines.append("   REGIME: SELLABLE (pin/suppression)." + ef)
            if not ef:
                for side in ("put", "call"):
                    s = suggest_spread(g, side)
                    if s:
                        lines.append(s)
        elif rc == "NEUTRAL":
            lines.append(f"   REGIME: 🟡 WAIT — spot only {g['flip_dist_pct']:.2f}% from flip "
                         f"({flip:.2f}). Regime can flip intraday; no clean edge. Re-check later."
                         + ef)
        else:
            lines.append("   REGIME: STAND ASIDE — negative gamma, trend/breakout risk."
                         " Directional only, no premium selling." + ef)
    lines.append(f"\n{sellable}/{len(SYMBOLS)} in a sellable regime. "
                 f"Spreads are SUGGESTIONS — only enter after Bookmap confirms the wall holds.")
    return "\n".join(lines)


def send_telegram(text):
    """Push to the dedicated options-flow bot (separate from the swing bot)."""
    import notify
    print("[telegram] sent" if notify.send(text) else "[telegram] not sent")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["yfinance", "schwab"], default="yfinance")
    ap.add_argument("--dte", type=int, default=2)
    ap.add_argument("--telegram", action="store_true")
    a = ap.parse_args()
    brief = build_brief(source=a.source, dte_max=a.dte)
    print(brief)
    if a.telegram:
        send_telegram(brief)
