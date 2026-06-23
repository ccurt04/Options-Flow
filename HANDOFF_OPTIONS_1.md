# Options-Flow Strategy — Session 1 Handoff

**Date:** 2026-06-03
**Purpose:** First options session. Drop into a new chat to resume. Sibling to the swing
strategy (`..\swing-screen\`), built as a **separate strategy** per the swing handoffs.

> **Isolation rule honored:** everything is in `options-flow\`. NO swing-screen file was
> edited. We read `..\swing-screen\data_cache.pkl` + `earnings_cache.json` and
> `..\Investment API Keys.txt` **read-only**.

---

## 0. User decisions made this session

- **Goal (unchanged):** $0 → six figures / 18mo, mostly job-funded. Options = speculative
  satellite. Demo phase, near-zero capital.
- **Structure chosen:** **credit spreads** (high win rate) — the correct version of the
  user's "reverse it for 75% win rate" intuition.
- **Horizon chosen:** **intraday via Bookmap** — but reconciled as *Bookmap times the
  entry / reads the level; the spread itself is held days-to-weeks (~30-45 DTE), NOT 0DTE.*
- **Data:** **keep modeling free for now** (Black-Scholes engine). Defer paid historical
  options data until account funded.
- **Validation engine:** Black-Scholes **modeled from the underlying**, with an explicit
  market-reality layer correcting all 6 BS failure modes the user listed.

---

## 1. The big findings (in order)

1. **Buying options on the flow signal LOSES.** Base long-call: 25.8% win, −0.157R, every
   sweep negative. Friction + theta + the put side (mega-cap bull universe) kill it.
2. **Long premium only works as a let-winners-run fat-tail trade:** 90 DTE, ride to expiry
   = **+0.213R** expectancy but only **14.6% win rate** (avg win +4.9R). Emotionally brutal,
   long losing streaks. The opposite of what the user wants.
3. **The "reverse it" insight, done right = SELL premium.** Credit spreads on the same
   signal:
   | Short Δ | Win rate | Expectancy | maxDD |
   |---|---|---|---|
   | 30Δ | 61.6% | −0.046R | −68% |
   | 20Δ | **69.4%** | −0.016R | −35% |
   | bull-put-only, low friction | ~65% | ~−0.02R | −36% |
   **Win-rate target HIT (62-69%). But expectancy is ~breakeven-to-slightly-negative** —
   high win rate alone doesn't make money; the rare losses + frictions edge it negative.
4. **What would tip it positive:** (a) real IV richer than modeled (variance risk premium),
   (b) tighter real mega-cap spreads than the conservative 6% model (at 3% → −0.028R, near
   breakeven), (c) **the Bookmap "level swept → exit now" rule cutting average loser size** —
   this is the core unproven thesis the forward paper-trade tests.

**Bottom line:** credit-spread structure is ~breakeven *before* any Bookmap edge. The
intraday order-flow read is the hypothesized alpha, and it is NOT backtestable for free —
only forward-paper-testable.

---

## 2. Data reality

- **Alpha Vantage HISTORICAL_OPTIONS = PREMIUM/paid** (free key returns "premium endpoint").
  Cannot backtest on real chains without ~$50/mo upgrade.
- **Alpha Vantage REALTIME_OPTIONS = works free** but row-limited, no Greeks/IV. Usable for
  a live flow detector.
- **yfinance live chain = full bid/ask/IV** — used by `strike_helper.py`. Works now.
- **Bookmap itself costs money** (subscription + L2/MBO feed) — separate spend, flagged.
- Intraday order-flow has **no free historical data** → the Bookmap layer is inherently
  live/discretionary, validated by forward paper-trading only.

---

## 3. Files built (all NEW, in `options-flow\`)

| File | Role | Status |
|---|---|---|
| `bs.py` | Pure Black-Scholes-Merton: price, Greeks, IV solver, delta→strike. No scipy (math.erf). | ✅ verified (parity, IV round-trip) |
| `option_model.py` | Market-reality layer: RV→IV with **skew + term structure**, **American intrinsic floor**, **dividends q**, **bid-ask + commission frictions**, event/IV-crush bump | ✅ verified |
| `config.py` | Read-only shared keys + underlying cache + per-ticker dividend yields | ✅ |
| `flow.py` | Signal layer. S1 accumulation / S2 distribution **historical proxy** (vol surge + close-location + thrust + trend) = backtestable. S3/S4 **live** yfinance unusual-activity + C/P. 1,091 signals/10y. | ✅ |
| `strategy.py` | Regime (IV-rank percentile, earnings proximity) + structure selection (long vs debit spread) | ✅ (used by long-premium tests) |
| `options_backtest.py` | Long-premium engine: reprices modeled option off **real** path, net of frictions, full sweeps (IV/friction/structure/earnings/direction) | ✅ (result: negative) |
| `options_iterate.py` | Long-premium tuning → found the +0.21R / 15%-win fat-tail config | ✅ |
| `credit_spread.py` | **THE chosen vehicle.** Sell put/call spreads, full management + sweeps. Net of frictions, real paths. | ✅ (62-69% win, ~breakeven) |
| `strike_helper.py` | Live free tool: ticker + Bookmap level → concrete spread (strikes, credit, max loss, R/R, win prob) via live chain or model fallback | ✅ verified (NVDA 205/195) |
| `BOOKMAP_CREDIT_SPREAD_PLAYBOOK.md` | Maps each Bookmap order-flow read (walls/absorption/sweeps/CVD) → credit-spread action + entry checklist + management | ✅ |
| `DESIGN.md` | Full spec incl. the 6 BS failure modes → mitigations table | ✅ |

Outputs saved: `options_backtest_{summary.json,trades.csv,log.txt}`,
`credit_spread_{summary.json,trades.csv,log.txt}`.

### The 6 Black-Scholes failure modes — how each is handled (per user's note)
1. **Smile/skew** → `iv_estimate` is a moneyness-skewed, term-tilted surface, never flat sigma.
2. **Fat tails/gaps** → backtest reprices off the **real historical path** (real gaps/crashes in P&L); no GBM simulation. + IV-crush model around earnings.
3. **American exercise** → `model_price` floors at intrinsic; exits sell-to-close, never exercise.
4. **Dividends** → per-ticker continuous yield `q` (BSM).
5. **Rates** → input `r`; minor for 30-45 DTE; no LEAPs.
6. **Frictions** → enter at ask / exit at bid, moneyness+DTE-scaled spread + $0.65/contract; ALL headline numbers are NET.

---

## 4. How the live loop works (current)

```
Daily (modeled, free):  flow.py S1/S2 -> which names + direction have a flow signal
Intraday (Bookmap, live): read order flow on the underlying -> is the level absorbing/held?
  - level HELD  -> place the spread
  - level SWEPT -> no trade (override the daily signal)
Strike:  python strike_helper.py TICKER --side put|call --level <Bookmap level> [--width --dte]
         -> SELL/BUY strikes, credit, max loss, reward/risk, win prob, management
Manage:  TP 50% | exit if level swept | 21 DTE time-exit | NO earnings hold | size <=5-10% risk
Log:     options_paper_journal.csv (NOT yet built) — log every spread vs model
```

---

## 5. Suggested NEXT STEPS (not yet built)

1. **`daily_options_brief.py`** — separate from the swing brief. Nightly: list names with a
   flow signal + a suggested spread + the level to watch on Bookmap tomorrow. (Reuse
   flow.py + strike_helper.py + Telegram from config.)
2. **`options_paper_journal.csv` + analyzer** — log every Bookmap-timed spread; after 20-30,
   measure whether the intraday read actually beats the ~breakeven model (the whole thesis).
3. **Bookmap setup** — user installs Bookmap + chooses a data feed; pick the underlyings to
   watch (/ES /NQ or SPY/QQQ for regime; the single names for level reads).
4. **(If funded)** upgrade Alpha Vantage (~$50/mo) → re-run `credit_spread.py` against REAL
   historical IV + bid/ask to settle breakeven-vs-positive. Replace `option_model.iv_estimate`
   with real chain IV.
5. **Refine signal**: the credit-spread edge needs the entry to beat delta-implied odds.
   Test gating spreads on stronger flow scores / IV-rank-high-only (sell when IV rich).

---

## 6. Honest caveats (do not oversell)

- Credit spreads are **~breakeven in the model**. Not a proven money-maker. The Bookmap edge
  is **unproven and unbacktestable for free**.
- High win rate ≠ profit. Avg win +0.14R vs avg loss −0.34R — one bad loss erases ~2.5 wins.
- Modeling options from the underlying **overstates** edge (no real IV crush detail, frictions
  imposed by formula). Treat net-of-everything numbers as optimistic.
- Near-zero account: size options risk **tiny** until BOTH funded AND the paper log proves the
  Bookmap edge. The **swing strategy remains the proven workhorse** (+16.8% CAGR, beats SPY).
- Don't trade 0DTE credit spreads. DTE stays 30-45; Bookmap only times entry.

---

## 7. Resume prompt

> "Read HANDOFF_OPTIONS_1.md in `...\AI Investment\options-flow\`. Continue from section 5
> step [N]" — likely: build `daily_options_brief.py`, or the paper journal + analyzer.
