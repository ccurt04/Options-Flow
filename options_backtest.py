"""
Options-flow backtest engine.

Core idea: a flow signal fires on the underlying (flow.flow_signal). We "buy" a
modeled option (strategy.build_trade) and then reprice it every forward day against
the REAL historical close path (strategy.value_position). Because we walk the actual
price series, real earnings gaps and crashes (fat tails, failure mode 2) are already
in the P&L -- we are NOT simulating smooth GBM.

R-multiple convention: every long-premium trade risks its debit, so R = entry_debit
and R_mult = (exit_value - debit) / debit. Frictions (bid-ask + commission) are baked
into both entry_debit and exit_value via option_model. All headline stats are NET.

Robustness knobs (swept in __main__): iv_markup, skew, spread_base, structure mode
(adaptive vs force-long), earnings avoidance on/off.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import json
import config
import flow
import strategy
import option_model as om


@dataclass
class Params:
    # signal
    vol_surge: float = flow.VOL_SURGE
    allow_short: bool = True
    # structure / IV model
    iv_markup: float = 1.20
    skew: float = 0.04
    spread_base: float = 0.06
    structure: str = "adaptive"      # 'adaptive' | 'force_long' | 'force_spread'
    dte: int = strategy.TARGET_DTE
    # exits (on premium)
    profit_target: float = 0.60      # +60% on debit -> take
    stop_loss: float = 0.50          # -50% on debit -> cut
    dte_exit: int = 10               # close when <= this many DTE remain
    underlying_stop: bool = True     # also cut if underlying breaks signal-bar extreme
    # regime
    earnings_block: bool = True
    earnings_block_days: int = strategy.EARNINGS_BLOCK_DAYS
    iv_crush_mult: float = 0.78      # IV haircut after a held-through earnings event
    rv_window: int = 20
    rv_hist_window: int = 252        # window for the IV-rank percentile


def _rv_at(df, i, window):
    closes = df["close"].iloc[max(0, i - window): i + 1].tolist()
    return om.realized_vol(closes, window)


def simulate_ticker(ticker, df, p: Params):
    """Run all flow trades for one ticker. Returns list of trade-result dicts."""
    df = flow.add_flow_features(df)
    q = config.div_yield(ticker)
    n = len(df)
    results = []
    i = flow.VOL_AVG_WIN
    # precompute a trailing rv history for regime percentile
    rv_series = [None] * n
    while i < n - 1:
        sig = flow.flow_signal(df, i, vol_surge=p.vol_surge, allow_short=p.allow_short)
        if not sig["dir"]:
            i += 1
            continue

        entry_idx = i + 1                      # enter at next bar's close (no look-ahead)
        if entry_idx >= n:
            break
        entry_date = df["date"].iloc[entry_idx]

        # R2 earnings block
        if p.earnings_block:
            dte_earn = strategy.days_to_earnings(ticker, entry_date)
            if dte_earn is not None and dte_earn <= p.earnings_block_days:
                i += 1
                continue

        S0 = float(df["close"].iloc[entry_idx])
        sig_low = float(df["low"].iloc[i])
        sig_high = float(df["high"].iloc[i])

        # realized vol + regime at entry
        rv0 = _rv_at(df, entry_idx, p.rv_window)
        hist = [_rv_at(df, j, p.rv_window)
                for j in range(max(flow.VOL_AVG_WIN, entry_idx - p.rv_hist_window),
                               entry_idx, 5)]
        regime, pctl = strategy.iv_regime(rv0, hist)
        if p.structure == "force_long":
            regime = "LOW"
        elif p.structure == "force_spread":
            regime = "HIGH"

        trade = strategy.build_trade(S0, sig["dir"], rv0, regime, q=q, dte=p.dte,
                                     iv_markup=p.iv_markup, skew=p.skew,
                                     spread_base=p.spread_base)
        debit = trade["entry_debit"]
        if debit <= 0.01:                      # degenerate / no premium
            i += 1
            continue

        # walk forward
        exit_val = None
        exit_reason = None
        days_held = 0
        earnings_passed = False
        max_days = min(p.dte, n - 1 - entry_idx)
        for d in range(1, max_days + 1):
            j = entry_idx + d
            days_held = d
            S = float(df["close"].iloc[j])
            cur_date = df["date"].iloc[j]
            rv = _rv_at(df, j, p.rv_window)

            # IV crush if an earnings event was passed during the hold
            de = strategy.days_to_earnings(ticker, df["date"].iloc[j - 1])
            if de is not None and de == 0:
                earnings_passed = True
            eff_markup = p.iv_markup * (p.iv_crush_mult if earnings_passed else 1.0)

            val = strategy.value_position(trade, S, d, rv, q=q,
                                          iv_markup=eff_markup, skew=p.skew,
                                          spread_base=p.spread_base)
            rmult = (val - debit) / debit

            # underlying structural stop (signal-bar extreme broken on close)
            if p.underlying_stop:
                if trade["kind"] == "call" and S < sig_low:
                    exit_val, exit_reason = val, "underlying_stop"; break
                if trade["kind"] == "put" and S > sig_high:
                    exit_val, exit_reason = val, "underlying_stop"; break
            # premium exits
            if rmult >= p.profit_target:
                exit_val, exit_reason = val, "target"; break
            if rmult <= -p.stop_loss:
                exit_val, exit_reason = val, "stop"; break
            # DTE / time exit
            if (p.dte - d) <= p.dte_exit:
                exit_val, exit_reason = val, "dte_exit"; break

        if exit_val is None:                   # fell off the end of data
            j = entry_idx + max_days
            S = float(df["close"].iloc[j])
            rv = _rv_at(df, j, p.rv_window)
            exit_val = strategy.value_position(trade, S, max_days, rv, q=q,
                                               iv_markup=p.iv_markup, skew=p.skew,
                                               spread_base=p.spread_base)
            exit_reason = "data_end"

        rmult = (exit_val - debit) / debit
        results.append({
            "ticker": ticker, "entry_date": str(entry_date)[:10],
            "dir": sig["dir"], "strat": sig.get("strat"),
            "structure": trade["structure"], "regime": trade["regime"],
            "score": sig["score"], "debit": round(debit, 3),
            "exit_value": round(exit_val, 3), "exit_reason": exit_reason,
            "days_held": days_held, "R": round(rmult, 3),
        })
        # avoid overlapping entries on the same name: skip past this trade's hold
        i = entry_idx + max(1, days_held)
    return results


def aggregate(trades):
    if not trades:
        return {"trades": 0}
    rs = [t["R"] for t in trades]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    n = len(rs)
    expectancy = sum(rs) / n
    win_rate = len(wins) / n
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    # sequential equity at fixed fractional risk (3% of equity per trade)
    eq = 1.0
    peak = 1.0
    maxdd = 0.0
    risk_frac = 0.03
    for r in rs:
        eq *= (1.0 + risk_frac * r)
        peak = max(peak, eq)
        maxdd = min(maxdd, eq / peak - 1.0)
    # exit reason histogram
    reasons = {}
    for t in trades:
        reasons[t["exit_reason"]] = reasons.get(t["exit_reason"], 0) + 1
    return {
        "trades": n,
        "win_rate": round(win_rate, 4),
        "expectancy_R": round(expectancy, 4),
        "avg_win_R": round(avg_win, 3),
        "avg_loss_R": round(avg_loss, 3),
        "total_R": round(sum(rs), 1),
        "equity_x": round(eq, 3),          # growth multiple at 3% risk/trade
        "max_dd": round(maxdd, 4),
        "exit_reasons": reasons,
    }


def run(p: Params, universe=None, data=None):
    data = data or config.load_underlying()
    universe = universe or config.load_qualified()
    all_trades = []
    for t in universe:
        if t not in data:
            continue
        all_trades.extend(simulate_ticker(t, data[t], p))
    stats = aggregate(all_trades)
    return stats, all_trades


def _fmt(stats):
    if stats.get("trades", 0) == 0:
        return "no trades"
    return (f"n={stats['trades']:4d}  win={stats['win_rate']*100:4.1f}%  "
            f"exp={stats['expectancy_R']:+.3f}R  "
            f"avgW={stats['avg_win_R']:+.2f} avgL={stats['avg_loss_R']:+.2f}  "
            f"totR={stats['total_R']:+.0f}  eq×={stats['equity_x']:.2f}  "
            f"DD={stats['max_dd']*100:.0f}%")


if __name__ == "__main__":
    data = config.load_underlying()
    uni = config.load_qualified()
    log = []

    def line(s=""):
        print(s); log.append(s)

    line("=" * 78)
    line("OPTIONS-FLOW BACKTEST  (modeled options, NET of frictions, real price paths)")
    line(f"universe={len(uni)} names   ~10y cached OHLC")
    line("=" * 78)

    base = Params()
    stats, trades = run(base, uni, data)
    line("\nBASE CASE (adaptive structure, IV=RV×1.2 + skew, spread 6%, earnings-block):")
    line("  " + _fmt(stats))
    line(f"  exit reasons: {stats['exit_reasons']}")

    # --- IV-assumption sweep (the biggest unknown) ---
    line("\nIV SWEEP (markup × skew):")
    for mk in (1.0, 1.2, 1.4):
        for sk in (0.0, 0.04):
            s, _ = run(Params(iv_markup=mk, skew=sk), uni, data)
            line(f"  markup={mk} skew={sk}:  {_fmt(s)}")

    # --- friction sweep (options edges die on spreads) ---
    line("\nFRICTION SWEEP (spread fraction of mid):")
    for sb in (0.03, 0.06, 0.10):
        s, _ = run(Params(spread_base=sb), uni, data)
        line(f"  spread_base={sb:.2f}:  {_fmt(s)}")

    # --- structure comparison ---
    line("\nSTRUCTURE:")
    for mode in ("adaptive", "force_long", "force_spread"):
        s, _ = run(Params(structure=mode), uni, data)
        line(f"  {mode:12s}:  {_fmt(s)}")

    # --- earnings avoidance on/off ---
    line("\nEARNINGS AVOIDANCE:")
    for eb in (True, False):
        s, _ = run(Params(earnings_block=eb), uni, data)
        line(f"  earnings_block={eb}:  {_fmt(s)}")

    # --- long-only vs allow shorts ---
    line("\nDIRECTION:")
    for short in (True, False):
        s, _ = run(Params(allow_short=short), uni, data)
        line(f"  allow_short={short}:  {_fmt(s)}")

    # save base trades + summary (options-flow folder ONLY)
    with open("options_backtest_summary.json", "w") as f:
        json.dump({"base": stats}, f, indent=2)
    import csv
    with open("options_backtest_trades.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(trades[0].keys()))
        w.writeheader(); w.writerows(trades)
    with open("options_backtest_log.txt", "w") as f:
        f.write("\n".join(log))
    line("\nsaved: options_backtest_summary.json, _trades.csv, _log.txt")
