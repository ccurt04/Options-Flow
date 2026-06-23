# Options-Flow Strategy — Design Spec

**Created:** 2026-06-03
**Status:** Build in progress (Session 4 — first options session)
**Author context:** Sibling to the swing strategy in `..\swing-screen\`. This is a
**separate strategy** per the swing handoffs — NOT v7.3 signals wrapped in options
(the project already proved that underperforms: fast exits + theta = death).

> **Isolation rule:** Everything for this strategy lives in `options-flow\`. We do
> NOT edit any file in `..\swing-screen\`. We read its `data_cache.pkl` (underlying
> OHLC) and the shared `..\Investment API Keys.txt` **read-only**.

---

## 0. The user's goal (unchanged)

$0 → six figures in 18 months, mostly via job contributions. Options layer = the
high-upside satellite. Demo/paper phase. Lean = **options-flow (smart money)**.
Validation now = **model option prices from the underlying via Black-Scholes**,
refine with real chains later.

---

## 1. Why Black-Scholes is only the skeleton (and how we correct it)

BS is the repricing engine, but its assumptions break in the real world. The build
addresses each failure mode explicitly. This is the whole reason for a separate
`option_model.py` "market-reality" layer on top of the pure `bs.py`.

| # | BS assumption | Real-world break | How THIS build handles it |
|---|---|---|---|
| 1 | Constant volatility across strikes | **Volatility smile/skew** — OTM IV > ATM IV | `option_model.iv_estimate()` adds a **skew curve** (IV rises for OTM puts / away-from-money) on top of a realized-vol base, plus a **term-structure** tilt by DTE. Never a single flat sigma. |
| 2 | Lognormal GBM, smooth paths | **Fat tails / gaps / crashes** | We **reprice off the REAL historical close path** of each name — actual earnings gaps and 2022/2020 crashes are already in the data. We do not simulate GBM. We additionally model an **IV spike on down-gaps** (puts gain) and stress-test. |
| 3 | European exercise | Listed equity options are **American** | `option_model.model_price()` floors price at **intrinsic value** (American early-exercise lower bound) so deep-ITM options never price below intrinsic. We also **exit by selling, not exercising**, capturing remaining time value. |
| 4 | No dividends | Many names pay (AAPL, MSFT, AVGO, TXN, QCOM, XOM, CVX…) | Use **BSM with per-ticker continuous dividend yield `q`**. Ex-div price drops are already in real OHLC. |
| 5 | Constant interest rate | Rates move | Short-dated (21–45 DTE) options are nearly rate-insensitive; `r` is a config input. Flagged as a real issue only for LEAPs, which this strategy does not trade. |
| 6 | Frictionless markets | **Bid-ask spreads, commissions, liquidity** — the dominant drag on options | `option_model.apply_friction()`: enter at the **ask**, exit at the **bid**, with a moneyness/DTE-scaled **spread fraction** + **$0.65/contract** commission (Schwab). Results reported **gross AND net**. Net is the number that matters. |

**Consequence:** every headline P&L is reported **net of frictions and with an
IV-assumption sensitivity band**, because IV (not direction) is the biggest unknown
when modeling options from the underlying alone.

---

## 2. Multi-strategy flow suite (pairing for alpha)

A single "buy calls on a volume spike" signal is fragile. We combine **complementary
flow edges** so they confirm each other and cover different regimes.

### Signal layer (direction + conviction)
- **S1 — Accumulation footprint (long bias):** volume surge (vol > k×avg) + strong
  up-close (close-location-value high) + uptrend (close>SMA200). Proxy for smart-money
  call buying. *Historical-backtestable from OHLCV.*
- **S2 — Distribution footprint (short bias):** mirror of S1 in a downtrend → puts.
- **S3 — Unusual options activity (live only):** yfinance current chain — call (or put)
  volume >> open interest, total option volume vs its own average, near-dated skew.
  Follows real sweeps. *Live signal; not historically backtestable on free data, so it
  is an overlay/confirmation, not a standalone backtested edge.*
- **S4 — C/P ratio sentiment:** directional confirmation + contrarian extreme flag.

### Regime layer (when, and how cheap)
- **R1 — IV rank / vol regime:** is option premium cheap or rich right now? Estimated
  from realized-vol percentile (proxy for IV rank). **Directly mitigates IV-crush risk.**
- **R2 — Earnings proximity:** never buy naked long premium into earnings (IV crush
  destroys it). Reuse the swing project's `earnings_cache.json` (read-only) if available.

### Structure layer (express the view to maximize alpha per unit risk)
- **T1 — Long call/put (max convexity):** chosen when **IV is LOW** (R1). Cheapest way
  to own gamma; biggest right-tail.
- **T2 — Debit vertical spread:** chosen when **IV is HIGH**. Caps cost, **cuts vega and
  theta** (addresses smile + IV-crush + frictions: less sensitive to the unknowns).
- **T3 — (future) credit spread / premium sell** when IV very high and signal is
  range/mean-revert. Not in v1.

**Pairing logic (v1):**
```
if S1 (or S3 live) bullish AND R2 not-blocked:
    if R1 IV LOW   -> T1 long call  (~30–40 delta, 30–45 DTE)
    if R1 IV HIGH  -> T2 call debit spread (long ~40Δ / short ~20Δ)
mirror for S2 bearish -> puts / put debit spread
S4 C/P used as conviction weight (size up when confirming, skip on contradiction)
```

This is the "pair multiple flow strategies" requirement: S1/S3 give the edge, S4 confirms,
R1 picks the cheapest structure, R2 dodges the IV-crush landmine, T1/T2 trade convexity
vs robustness by regime.

---

## 3. Exit rules (long premium)

- **Profit target:** +X% on premium (default +60%; flow trades take profits fast).
- **Stop:** −Y% on premium (default −50%) OR underlying closes below signal-bar low.
- **Time/DTE exit:** close at **≤10 DTE** remaining to dodge the gamma/theta cliff.
- **Underlying trail (optional):** mirror the swing V2 idea — trail underlying by ATR,
  exit option when underlying trail breaks. Tested as a variant.

All exits **sell to close** (capture time value), never exercise.

---

## 4. Validation plan

1. Backtest S1/S2 over the 73-name, ~10y cached OHLC, repricing modeled options off the
   **real** forward path. Report gross + **net** R-multiple, win%, expectancy, max DD.
2. **IV sensitivity sweep:** rerun at IV = RV×{1.0, 1.2, 1.4} and with/without skew. If
   the edge only survives at unrealistically cheap IV, it is not real.
3. **Friction sensitivity:** spread fraction {3%, 6%, 10%} of mid. Options edges die on
   spreads — this is the make-or-break test.
4. **Structure comparison:** T1 long call vs T2 debit spread on the same signals.
5. **Earnings on/off:** confirm R2 (earnings avoidance) helps, not hurts.
6. Only after net edge is shown: build a **live brief** (separate from the swing brief)
   using yfinance live chains for S3/S4, and paper-trade in the demo.

**Honest priors:** modeling options from the underlying overstates edge (no real IV
crush, no real spreads unless we impose them). The friction + IV sweeps exist precisely
to keep us honest. Treat net-of-everything, IV×1.2-with-skew numbers as the realistic case.

---

## 5. File plan (all NEW, in `options-flow\`)

| File | Role | Status |
|---|---|---|
| `bs.py` | Pure Black-Scholes-Merton pricer + Greeks + IV/delta solvers (no scipy) | ✅ built + verified |
| `option_model.py` | Market-reality layer: skew/term IV, dividends, American floor, frictions | next |
| `flow.py` | Signal layer: S1/S2 historical proxies + S3/S4 live yfinance scanner | next |
| `strategy.py` | Regime (R1/R2) + structure selection (T1/T2) + pairing logic | next |
| `options_backtest.py` | Engine: reprice off real path, exits, gross/net, sweeps | next |
| `config.py` | Read shared keys + cache **read-only** (own copy, no swing edits) | next |
| `DESIGN.md` | This file | ✅ |
| `HANDOFF_OPTIONS_1.md` | Session handoff when we pause | at end |

---

## 6. Open decisions / future

- Real historical chains (Polygon $29/mo) gated behind account ≥ $5K — for now we model.
- GEX / dealer-gamma positioning (S5) needs paid flow data — future.
- Calendar/diagonal structures (exploit term structure) — future.
- Live S3 sweep detection quality depends on yfinance EOD volume (no intraday sweeps);
  upgrade path is Polygon/Unusual Whales when funded.
