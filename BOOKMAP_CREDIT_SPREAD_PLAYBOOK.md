# Bookmap → Credit-Spread Playbook

**Created:** 2026-06-03
**Strategy:** Use Bookmap intraday order flow on the **underlying** to time entries for
**defined-risk credit spreads** held days-to-weeks. Bookmap answers the one question a
spread seller is betting on: *"will this price level hold?"*

> **Reality check (read first):**
> - Bookmap is a **live, discretionary** tool. This layer is validated by **forward
>   paper-trading in the ThinkorSwim demo**, NOT by a historical backtest — there is no
>   free historical order-book data, and our engine is daily bars.
> - Bookmap costs money (subscription + a real-time L2/MBO feed). Separate spend.
> - The credit-spread **structure** (strikes, credit, win-prob, management) stays on the
>   free Black-Scholes model in this folder. Bookmap only times the entry.
> - We are NOT doing 0DTE intraday spreads. DTE stays ~30–45. Order flow picks the moment.

---

## 0. The core idea

A credit spread is a bet that price **stays on one side of your short strike**. That is
*literally* a bet about whether a level holds. Bookmap shows you, in real time, where the
big resting liquidity is and whether it is being **absorbed** (held) or **swept** (broken).
That is higher-resolution information about "will this level hold" than any daily-bar
indicator. So:

- **Bull put spread** (bullish / neutral): sell below a level order flow says is **support
  that is holding**.
- **Bear call spread** (bearish / neutral): sell above a level order flow says is
  **resistance that is holding**.

The daily flow signal (`flow.py` S1/S2 accumulation/distribution) still picks the
**direction + the names**. Bookmap picks the **moment + the strike anchor**.

---

## 1. What to watch in Bookmap (the reads)

Bookmap shows a heatmap of resting limit orders (brighter = more size) plus executed-trade
dots and (on paid tiers) CVD / volume delta. The reads that matter for spread selling:

| Read | What it looks like | What it means | Credit-spread action |
|---|---|---|---|
| **Liquidity wall** | A thick, persistent bright band in the heatmap | Large resting orders = a level big players defend | Anchor the **short strike just beyond** the wall (sell puts below a bid wall / calls above an offer wall) |
| **Absorption** | Price pushes into a wall, lots of trade dots print INTO it, but price does **not** break | A big player is soaking up all the aggression — the level is holding | **Strong** entry. The held level is your spread's cushion |
| **Sweep / aggression** | Heatmap level gets eaten, price tears through | Aggressors broke the level — it did NOT hold | **Stand down / opposite side.** Do not sell premium toward a swept level |
| **Pulled liquidity (spoof)** | A wall vanishes as price approaches | The "support" was fake | No trade — the level you'd anchor to isn't real |
| **Iceberg / refreshing bid** | A level keeps printing trades but the size never depletes | Hidden buyer reloading = strong hidden support | Confidence boost for a put spread below it |
| **CVD / delta divergence** | Price makes a low but cumulative delta makes a higher low | Sellers exhausting; buyers stepping under | Confirms a put-spread entry (bullish) |

**One-line rule:** *Sell premium AWAY FROM the side where liquidity is absorbing, never
toward a level that is being swept.*

---

## 2. The underlying you watch (not the option)

Bookmap reads order flow on a **liquid, centrally-traded instrument**. Options chains are
not where you read flow. Watch one of:

- **Index proxies:** `/ES`, `/NQ` futures, or `SPY` / `QQQ` — deepest books, cleanest flow.
  Use these for **market-wide** timing (risk-on/off) for spreads on tech names.
- **The single name itself** (e.g. `NVDA`, `AAPL`) — for name-specific level reads. Mega-caps
  in our universe have deep enough books to read.

You read flow on the underlying, then place the spread on **that name's options**.

---

## 3. Entry checklist (combine the layers)

A trade needs ALL of:

1. **Daily flow signal fired** (`daily_options_brief` — direction + name; see §6).
2. **Regime OK** (not blocked by earnings within 5 days; VIX not in panic).
3. **Bookmap confirmation on the underlying**, day-of:
   - For a **put spread**: a bid-side liquidity wall is **absorbing** below current price,
     CVD not breaking down, no sweep through support.
   - For a **call spread**: an offer-side wall is **absorbing** above price.
4. **Strike anchor:** short strike placed just **beyond the held wall**, targeting ~20–30Δ
   (use the strike helper / model). Long strike one width further OTM for defined risk.
5. **Credit ≥ ~1/3 of width** (so reward/risk isn't garbage after frictions).

If Bookmap shows the level **breaking/sweeping**, the daily signal is **overridden — no
trade**. That is the entire point of adding the intraday layer.

---

## 4. Strike & structure (from the model, free)

- **DTE:** 30–45 (theta sweet spot, survives a few days of noise).
- **Short leg:** ~20–30Δ → ~62–69% modeled win rate (matches the backtest finding).
- **Long leg:** 1 strike-width further OTM (defined risk = width − credit).
- **Anchor to the wall:** if Bookmap shows a hard absorbing bid at \$X, put the short put
  strike at or just below \$X so the wall is your cushion.

Use `strike_helper.py` (next build) to convert "underlying price + the level you see on
Bookmap" → concrete strikes + credit + max loss + modeled win prob.

---

## 5. Management (premium-selling discipline)

From the credit-spread backtest sweeps, the least-bad / most-robust management was:

- **Take profit at 50%** of max credit (don't get greedy; theta already paid you).
- **Stop at 2× credit** loss, OR — better with Bookmap — **exit when the anchor level is
  swept** (your thesis is dead the moment the wall breaks; don't wait for the 2× stop).
- **Time exit at 21 DTE** (gamma risk climbs into expiry).
- **Never hold a short spread through that name's earnings** (gap risk uncapped relative
  to the small credit).
- One spread per name. Cap concurrent risk (e.g. total defined-risk ≤ 5–10% of account).

**Bookmap upgrade to management:** the daily-bar backtest had to use a mechanical 2× stop.
Live, the Bookmap "level swept → exit now" rule should cut the *size* of the average loss
versus the backtest — which is exactly the lever that turns a ~breakeven credit-spread
into a positive one. This is the hypothesis the forward paper-trade tests.

---

## 6. What gets built around this (free)

| Piece | Role | Status |
|---|---|---|
| `flow.py` S1/S2 | Daily direction + name selection | ✅ built |
| `credit_spread.py` | Structure + management model + backtest (the vehicle) | ✅ built |
| `strike_helper.py` | "underlying price + Bookmap level → concrete spread" (uses free AV realtime chain or the model) | NEXT |
| `daily_options_brief.py` | Nightly: which names have a flow signal + suggested spread to watch on Bookmap tomorrow (separate from the swing brief) | after helper |
| Forward paper log | `options_paper_journal.csv` — log every Bookmap-timed spread vs the model to measure if the intraday read actually adds edge | ongoing |

---

## 7. Honest expectations

- The credit-spread structure is ~**breakeven in the model** before any Bookmap edge.
- The **entire thesis** of adding Bookmap is that an order-flow "is this level holding?"
  read improves entry timing and cuts loser size enough to push expectancy positive.
- That thesis is **unproven and unbacktestable for free.** It is validated only by
  disciplined forward paper-trading in the demo. Treat the first 20–30 paper spreads as
  the experiment, not as income.
- Risk framing for a near-zero / job-funded account: this is the **speculative satellite**.
  The swing strategy remains the proven workhorse. Size options risk tiny until both the
  account is funded AND the paper log shows the Bookmap edge is real.
