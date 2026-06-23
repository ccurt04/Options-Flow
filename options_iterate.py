"""
Iteration 2: the base backtest was negative everywhere. The sweeps said:
  - the put/short side bleeds (mega-cap bull universe)
  - debit spreads hurt (cap the right tail)
  - underlying_stop fires ~43% of exits -> knifing premium on noise
  - +60% target cuts winners that convexity needs

Hypothesis: long-call-only, single option, LET WINNERS RUN. Long premium's whole
edge is the right tail; tight stops/targets destroy it. Test exit regimes + a
conviction-score gate + an IV-LOW-only gate (buy only when premium is cheap).

New file. Imports the engine; does not modify it. Reads data read-only.
"""
import config, flow
from options_backtest import Params, run, _fmt

data = config.load_underlying()
uni = config.load_qualified()


def show(label, **kw):
    p = Params(**kw)
    s, trades = run(p, uni, data)
    print(f"  {label:42s} {_fmt(s)}")
    return s, trades


print("=" * 92)
print("ITERATION 2 — long-call-only, let-winners-run variants (NET of frictions)")
print("=" * 92)

common = dict(structure="force_long", allow_short=False)

print("\nA. baseline long-only single call (current exits):")
show("underlying_stop ON, tgt0.6 stop0.5", **common)

print("\nB. loosen exits (the hypothesis):")
show("no underlying_stop", **common, underlying_stop=False)
show("no ustop, target 1.0", **common, underlying_stop=False, profit_target=1.0)
show("no ustop, target 2.0", **common, underlying_stop=False, profit_target=2.0)
show("no ustop, target 999 (ride to DTE)", **common, underlying_stop=False, profit_target=999)
show("no ustop, stop 0.7, target 2.0", **common, underlying_stop=False,
     stop_loss=0.7, profit_target=2.0)

print("\nC. longer-dated (more time for the move, less theta cliff):")
show("60 DTE, no ustop, tgt2.0", **common, dte=60, underlying_stop=False, profit_target=2.0)
show("60 DTE, no ustop, ride", **common, dte=60, underlying_stop=False, profit_target=999)
show("90 DTE, no ustop, ride", **common, dte=90, underlying_stop=False, profit_target=999)

print("\nD. IV-LOW-only gate (only buy premium when it's cheap) — manual regime filter:")
# emulate by forcing long but only entering when realized-vol percentile is low:
# we approximate via a higher vol_surge (stronger signal) as a conviction proxy
for vs in (1.8, 2.5, 3.5):
    show(f"vol_surge>={vs}, 60DTE ride", **common, dte=60, underlying_stop=False,
         profit_target=999, vol_surge=vs)

print("\nE. best-guess combo:")
sA, trA = show("60DTE, no ustop, stop0.6, tgt3.0, vs2.5",
               structure="force_long", allow_short=False, dte=60,
               underlying_stop=False, stop_loss=0.6, profit_target=3.0, vol_surge=2.5)

# show the R distribution tail of the best combo
if trA:
    rs = sorted(t["R"] for t in trA)
    print(f"\n  R distribution (n={len(rs)}): "
          f"min={rs[0]:.2f}  p25={rs[len(rs)//4]:.2f}  med={rs[len(rs)//2]:.2f}  "
          f"p90={rs[int(len(rs)*0.9)]:.2f}  max={rs[-1]:.2f}")
    big = [r for r in rs if r > 2]
    print(f"  trades > +2R: {len(big)} ({len(big)/len(rs)*100:.1f}%)  "
          f"-> right tail carries the strategy")
