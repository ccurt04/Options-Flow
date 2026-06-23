"""
THE "REVERSE IT" IDEA, DONE CORRECTLY.

Iteration 1+2 proved that BUYING options on the flow signal is a low-win-rate,
fat-right-tail game (best config: 90 DTE ride = +0.21R but only 14.6% win rate).
You cannot get a 62%+ win rate by buying premium, and you cannot get it by simply
flipping call->put (frictions are paid either way; the put side was the worst).

The TRUE inverse of "buy premium" is "SELL premium." Premium sellers win most of the
time (theta decay + most options expire OTM) -> naturally 65-80% win rate. We express
the bullish flow signal as a DEFINED-RISK bull PUT credit spread (sell ~30Δ put, buy a
further-OTM ~15Δ put). Bearish signal -> bear CALL credit spread.

Why this also fixes the BS failure modes that hurt buyers:
  - IV crush (failure mode 1/2) now HELPS us -- we are short vega.
  - Theta now HELPS us -- we are short time value.
  - Defined risk caps the fat-tail loss (failure mode 2) at spread width - credit.
Frictions (failure mode 6) still bite (we cross the spread on 2 legs in and out) and
are fully modeled. Win rate is NOT the goal by itself -- expectancy is -- but this is
the right structure to GET the win rate the user wants. Reported: both.

R convention: risk = max loss = width - credit. R_mult = pnl / max_loss.
New file; reuses bs/option_model/flow/config read-only.
"""
from __future__ import annotations
from dataclasses import dataclass
import json, csv
import config, flow, bs
import option_model as om
import strategy


@dataclass
class CParams:
    vol_surge: float = flow.VOL_SURGE
    allow_short: bool = True          # bear call spreads on distribution signals
    dte: int = 40
    short_delta: float = 0.30         # short leg ~30Δ (defines win prob ~70%)
    long_delta: float = 0.15          # long protective leg ~15Δ
    iv_markup: float = 1.20
    skew: float = 0.04
    spread_base: float = 0.06
    # management (standard premium-selling rules)
    take_profit: float = 0.50         # close at 50% of max credit captured
    stop_mult: float = 2.0            # stop when loss reaches stop_mult x credit
    dte_exit: int = 21                # close at 21 DTE (avoid gamma risk)
    earnings_block: bool = True
    earnings_block_days: int = 5
    iv_crush_mult: float = 0.78
    rv_window: int = 20


def _rv_at(df, i, window):
    closes = df["close"].iloc[max(0, i - window): i + 1].tolist()
    return om.realized_vol(closes, window)


def _spread_legs(S, direction, rv, r, q, dte, sd, ld, markup, skew):
    """Return (short_K, long_K, kind). Bullish -> put spread below S; bearish -> call
    spread above S."""
    kind = "put" if direction == "call" else "call"   # bullish signal sells PUTs
    T = dte / 365.0
    atm_iv = om.iv_estimate(rv, S, S, dte, kind, markup, skew)
    short_K = bs.strike_for_delta(S, T, r, atm_iv, sd, kind, q)
    long_K = bs.strike_for_delta(S, T, r, atm_iv, ld, kind, q)
    # protective long must be further OTM than short
    if kind == "put" and long_K >= short_K:
        long_K = short_K * 0.95
    if kind == "call" and long_K <= short_K:
        long_K = short_K * 1.05
    return short_K, long_K, kind


def _spread_credit(S, short_K, long_K, kind, T, r, q, rv, dte_left, markup, skew, sb):
    """Net credit to OPEN (sell short@bid, buy long@ask), per share, frictions in."""
    iv_s = om.iv_estimate(rv, S, short_K, dte_left, kind, markup, skew)
    bid_s, ask_s, _ = om.quote(S, short_K, T, r, iv_s, kind, q, dte_left, sb)
    iv_l = om.iv_estimate(rv, S, long_K, dte_left, kind, markup, skew)
    bid_l, ask_l, _ = om.quote(S, long_K, T, r, iv_l, kind, q, dte_left, sb)
    credit = om.fill_cost(bid_s, 1, side="sell") - om.fill_cost(ask_l, 1, side="buy")
    return credit / 100.0


def _spread_cost_to_close(S, short_K, long_K, kind, T, r, q, rv, dte_left, markup, skew, sb):
    """Cost to CLOSE (buy back short@ask, sell long@bid), per share, frictions in."""
    iv_s = om.iv_estimate(rv, S, short_K, dte_left, kind, markup, skew)
    bid_s, ask_s, _ = om.quote(S, short_K, T, r, iv_s, kind, q, dte_left, sb)
    iv_l = om.iv_estimate(rv, S, long_K, dte_left, kind, markup, skew)
    bid_l, ask_l, _ = om.quote(S, long_K, T, r, iv_l, kind, q, dte_left, sb)
    cost = om.fill_cost(ask_s, 1, side="buy") - om.fill_cost(bid_l, 1, side="sell")
    return cost / 100.0


def simulate_ticker(ticker, df, p: CParams):
    df = flow.add_flow_features(df)
    q = config.div_yield(ticker)
    r = config.RISK_FREE
    n = len(df)
    out = []
    i = flow.VOL_AVG_WIN
    while i < n - 1:
        sig = flow.flow_signal(df, i, vol_surge=p.vol_surge, allow_short=p.allow_short)
        if not sig["dir"]:
            i += 1; continue
        entry_idx = i + 1
        if entry_idx >= n: break
        entry_date = df["date"].iloc[entry_idx]
        if p.earnings_block:
            de = strategy.days_to_earnings(ticker, entry_date)
            if de is not None and de <= p.earnings_block_days:
                i += 1; continue

        S0 = float(df["close"].iloc[entry_idx])
        rv0 = _rv_at(df, entry_idx, p.rv_window)
        short_K, long_K, kind = _spread_legs(S0, sig["dir"], rv0, r, q, p.dte,
                                             p.short_delta, p.long_delta,
                                             p.iv_markup, p.skew)
        width = abs(short_K - long_K)
        T0 = p.dte / 365.0
        credit = _spread_credit(S0, short_K, long_K, kind, T0, r, q, rv0, p.dte,
                                p.iv_markup, p.skew, p.spread_base)
        max_loss = width - credit
        if credit <= 0.01 or max_loss <= 0.01:
            i += 1; continue

        exit_pnl = None; reason = None; days_held = 0; earnings_passed = False
        max_days = min(p.dte, n - 1 - entry_idx)
        for d in range(1, max_days + 1):
            j = entry_idx + d
            days_held = d
            S = float(df["close"].iloc[j])
            rv = _rv_at(df, j, p.rv_window)
            dte_left = p.dte - d
            de = strategy.days_to_earnings(ticker, df["date"].iloc[j - 1])
            if de is not None and de == 0:
                earnings_passed = True
            eff = p.iv_markup * (p.iv_crush_mult if earnings_passed else 1.0)
            cost = _spread_cost_to_close(S, short_K, long_K, kind, dte_left / 365.0,
                                         r, q, rv, dte_left, eff, p.skew, p.spread_base)
            pnl = credit - cost          # we keep (credit - cost_to_close)
            if pnl >= p.take_profit * credit:
                exit_pnl, reason = pnl, "take_profit"; break
            if pnl <= -p.stop_mult * credit:
                exit_pnl, reason = pnl, "stop"; break
            if dte_left <= p.dte_exit:
                exit_pnl, reason = pnl, "dte_exit"; break
        if exit_pnl is None:
            # held to expiry: settle by intrinsic of the spread
            j = entry_idx + max_days
            S = float(df["close"].iloc[j])
            if kind == "put":
                intr = max(0.0, short_K - S) - max(0.0, long_K - S)
            else:
                intr = max(0.0, S - short_K) - max(0.0, S - long_K)
            exit_pnl = credit - intr
            reason = "expiry"

        rmult = exit_pnl / max_loss
        out.append({
            "ticker": ticker, "entry_date": str(entry_date)[:10], "dir": sig["dir"],
            "kind": kind, "short_K": round(short_K, 2), "long_K": round(long_K, 2),
            "width": round(width, 2), "credit": round(credit, 3),
            "max_loss": round(max_loss, 3), "pnl": round(exit_pnl, 3),
            "reason": reason, "days_held": days_held, "R": round(rmult, 3),
        })
        i = entry_idx + max(1, days_held)
    return out


def aggregate(trades):
    if not trades:
        return {"trades": 0}
    rs = [t["R"] for t in trades]
    wins = [r for r in rs if r > 0]
    n = len(rs)
    eq = 1.0; peak = 1.0; maxdd = 0.0; risk = 0.03
    for r in rs:
        eq *= (1 + risk * r); peak = max(peak, eq); maxdd = min(maxdd, eq/peak - 1)
    reasons = {}
    for t in trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    return {
        "trades": n, "win_rate": round(len(wins)/n, 4),
        "expectancy_R": round(sum(rs)/n, 4),
        "avg_win_R": round(sum(wins)/len(wins), 3) if wins else 0,
        "avg_loss_R": round(sum(r for r in rs if r <= 0)/max(1, n-len(wins)), 3),
        "total_R": round(sum(rs), 1), "equity_x": round(eq, 3),
        "max_dd": round(maxdd, 4), "exit_reasons": reasons,
    }


def run(p: CParams, universe=None, data=None):
    data = data or config.load_underlying()
    universe = universe or config.load_qualified()
    trades = []
    for t in universe:
        if t in data:
            trades.extend(simulate_ticker(t, data[t], p))
    return aggregate(trades), trades


def _fmt(s):
    if s.get("trades", 0) == 0: return "no trades"
    return (f"n={s['trades']:4d}  win={s['win_rate']*100:4.1f}%  exp={s['expectancy_R']:+.3f}R  "
            f"avgW={s['avg_win_R']:+.2f} avgL={s['avg_loss_R']:+.2f}  totR={s['total_R']:+.0f}  "
            f"eq×={s['equity_x']:.2f}  DD={s['max_dd']*100:.0f}%")


if __name__ == "__main__":
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    data = config.load_underlying(); uni = config.load_qualified()
    log = []
    def line(s=""):
        print(s); log.append(s)
    line("=" * 92)
    line("CREDIT-SPREAD BACKTEST — sell premium on flow signal (NET of frictions, real paths)")
    line("=" * 92)

    line("\nBASE (sell 30Δ/buy 15Δ, 40DTE, TP50%, stop 2×credit, 21DTE exit):")
    s, tr = run(CParams(), uni, data)
    line("  " + _fmt(s)); line(f"  exits: {s['exit_reasons']}")

    line("\nSHORT-LEG DELTA (lower Δ = higher win prob, smaller credit):")
    for sd in (0.40, 0.30, 0.20, 0.15):
        s2, _ = run(CParams(short_delta=sd, long_delta=max(0.05, sd-0.15)), uni, data)
        line(f"  short {int(sd*100)}Δ:  {_fmt(s2)}")

    line("\nMANAGEMENT (take-profit %):")
    for tp in (0.25, 0.50, 0.75, 1.0):
        s2, _ = run(CParams(take_profit=tp), uni, data)
        line(f"  TP {int(tp*100)}%:  {_fmt(s2)}")

    line("\nSTOP (× credit):")
    for sm in (1.0, 2.0, 3.0, 99.0):
        s2, _ = run(CParams(stop_mult=sm), uni, data)
        line(f"  stop {sm:g}×:  {_fmt(s2)}")

    line("\nFRICTION SWEEP (2 legs each way — sellers cross more spread):")
    for sb in (0.03, 0.06, 0.10):
        s2, _ = run(CParams(spread_base=sb), uni, data)
        line(f"  spread {sb:.2f}:  {_fmt(s2)}")

    line("\nDIRECTION:")
    for short in (True, False):
        s2, _ = run(CParams(allow_short=short), uni, data)
        line(f"  allow_short={short}:  {_fmt(s2)}")

    with open("credit_spread_summary.json", "w") as f:
        json.dump({"base": s}, f, indent=2)
    if tr:
        with open("credit_spread_trades.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(tr[0].keys())); w.writeheader(); w.writerows(tr)
    with open("credit_spread_log.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(log))
    line("\nsaved: credit_spread_summary.json, _trades.csv, _log.txt")
