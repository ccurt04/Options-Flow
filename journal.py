"""
Paper-trade journal for the intraday GEX credit-spread strategy.

Two jobs:
  1. Make logging trivial:  python journal.py add "symbol=AAPL;side=put;short_K=310;..."
  2. Grade you honestly:    python journal.py stats
     -> performance (win rate vs the 62% goal, expectancy in R) AND rule-adherence
        (did you ONLY trade POSITIVE regime? did you confirm the wall on Bookmap?).

The whole point of paper phase: this strategy's intraday timing edge is NOT backtestable
on free data, so the journal IS the validation. Log every trade; after ~20-30 we get the
first real read on whether GEX+Bookmap credit spreads actually clear 62% net of frictions.

R convention: R = exit_pnl / max_loss (per share). Win = R > 0. Edit the CSV in Excel too;
this just appends + analyzes.
"""
from __future__ import annotations
import sys, csv
from pathlib import Path

CSV = Path(__file__).parent / "paper_journal.csv"
COLS = ["entry_date", "entry_time", "symbol", "regime", "net_gex", "gamma_flip",
        "spot_entry", "side", "short_K", "long_K", "width", "credit", "max_loss",
        "contracts", "bookmap_confirm", "entry_reason", "exit_date", "exit_time",
        "exit_pnl", "exit_reason", "R", "notes"]


def _rows():
    if not CSV.exists():
        return []
    with open(CSV, newline="") as f:
        return [r for r in csv.DictReader(f)
                if "EXAMPLE" not in (r.get("entry_reason", "") + r.get("notes", "")).upper()]


def add(kv):
    """kv = 'symbol=AAPL;side=put;short_K=310;long_K=307;credit=0.82;max_loss=2.18;...'"""
    row = {c: "" for c in COLS}
    for pair in kv.split(";"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            k = k.strip()
            if k in row:
                row[k] = v.strip()
    # auto-compute R if pnl + max_loss given and R blank
    if not row["R"] and row["exit_pnl"] and row["max_loss"]:
        try:
            row["R"] = f"{float(row['exit_pnl']) / float(row['max_loss']):.3f}"
        except (ValueError, ZeroDivisionError):
            pass
    new = not CSV.exists()
    with open(CSV, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        if new:
            w.writeheader()
        w.writerow(row)
    print("[logged]", {k: v for k, v in row.items() if v})


def _f(x):
    try:
        return float(x)
    except (ValueError, TypeError):
        return None


def stats():
    rows = _rows()
    closed = [r for r in rows if _f(r.get("R")) is not None]
    print("=" * 70)
    print(f"PAPER JOURNAL — {len(rows)} logged, {len(closed)} closed")
    print("=" * 70)
    if not closed:
        print("No closed trades yet. Log trades as you paper-trade:")
        print('  python journal.py add "symbol=AAPL;regime=POSITIVE;side=put;'
              'short_K=310;long_K=307;width=3;credit=0.82;max_loss=2.18;contracts=1;'
              'bookmap_confirm=Y;entry_reason=put wall 310 held"')
        print("\nSample-size rules: <10 ignore | 10-20 direction only | 20+ first read | 30+ decide.")
        return

    R = [_f(r["R"]) for r in closed]
    wins = [r for r in R if r > 0]
    n = len(R)
    wr = len(wins) / n
    exp = sum(R) / n
    avgw = sum(wins) / len(wins) if wins else 0
    losers = [r for r in R if r <= 0]
    avgl = sum(losers) / len(losers) if losers else 0
    print(f"  win rate   : {wr*100:.1f}%   (GOAL 62%+)  {'✅' if wr>=0.62 else '⚠️ below goal'}")
    print(f"  expectancy : {exp:+.3f}R   {'✅ positive' if exp>0 else '❌ negative — edge not proven'}")
    print(f"  avg win    : {avgw:+.2f}R   avg loss {avgl:+.2f}R")
    print(f"  total      : {sum(R):+.1f}R over {n} trades")

    # by regime
    print("\n  by entry regime:")
    for reg in ("POSITIVE", "NEUTRAL", "NEGATIVE", ""):
        sub = [_f(r["R"]) for r in closed if r.get("regime", "").upper() == reg]
        if sub:
            label = reg or "(blank)"
            print(f"    {label:9s}: n={len(sub):2d}  win={sum(1 for x in sub if x>0)/len(sub)*100:4.0f}%  "
                  f"exp={sum(sub)/len(sub):+.3f}R")

    # rule adherence (the behavioral audit)
    print("\n  RULE ADHERENCE (these should be ZERO):")
    bad_regime = [r for r in closed if r.get("regime", "").upper() != "POSITIVE"]
    no_bm = [r for r in closed if r.get("bookmap_confirm", "").upper() not in ("Y", "YES")]
    print(f"    traded non-POSITIVE regime : {len(bad_regime)}"
          + ("  ⚠️ you sold premium off-regime" if bad_regime else "  ✅"))
    print(f"    no Bookmap confirm         : {len(no_bm)}"
          + ("  ⚠️ entered without level confirmation" if no_bm else "  ✅"))
    if bad_regime:
        off = [x for x in (_f(r["R"]) for r in bad_regime)]
        print(f"      -> off-regime trades expectancy {sum(off)/len(off):+.3f}R "
              f"(compare to POSITIVE above — this is WHY the regime filter exists)")

    if n < 10:
        print("\n  ⚠️ <10 trades — not enough to read. Keep logging.")
    elif n < 20:
        print("\n  direction only (10-20 trades). Don't change the strategy yet.")
    elif n < 30:
        print("\n  first real read (20+). Note tendencies, hold the rules.")
    else:
        print("\n  decision-grade sample (30+). If win<62% or exp<0 net, the intraday edge isn't there.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "stats"
    if cmd == "add" and len(sys.argv) > 2:
        add(sys.argv[2])
    else:
        stats()
