# Intraday GEX Credit-Spread — Strategy Rules

**Status:** paper/demo. The structure is sound; the intraday timing edge is UNPROVEN until
the paper journal says otherwise. Every number below has a reason — don't change one without
understanding the why.

---

## 0. The thesis (one line)

In a **positive-gamma** regime, dealers hedge by fading moves, so price gets **pinned**
between the put wall and call wall. We **sell a defined-risk credit spread just past a wall**,
collect theta as the pin holds, and exit fast. GEX picks the regime + levels; **Bookmap
confirms the wall is real**; the spread defines the risk.

The edge is supposed to come from stacking three independent things in our favor:
1. **Delta odds** — a ~25-30Δ short strike is ~70-75% likely to expire OTM by itself.
2. **Positive GEX pin** — dealer hedging actively pushes price back toward the walls.
3. **Bookmap confirmation** — real resting liquidity is defending the level right now.
Win rate target **62%+** net of frictions. Anything less and the structure isn't earning its risk.

---

## 1. Universe & horizon

- **Symbols:** MSFT, AAPL, SPY (proxy for /ES→SPX). These have the deepest options books +
  free Bookmap on ToS. Do **not** add names — thin chains make GEX noise and spreads illiquid.
- **Horizon:** **1–2 DTE** spreads, **held minutes to ~1 day**. Not 0DTE (gamma knife), not weeks.

**Why 1–2 DTE:** theta (time decay) is largest in the final ~48 hours of an option's life — that's
the premium we're harvesting, fastest. The cost is that **gamma** (how violently the short reacts to
the underlying) is also largest there, so the same setup that decays fast also blows up fast if the
wall fails. That trade-off is the whole reason the exit rules below are strict and fast.

---

## 2. RISK MANAGEMENT (sizing & account limits)

| Rule | Value | Why |
|---|---|---|
| Risk per trade | **1–2% of account** on the spread's **max loss** (= width − credit) | Defined-risk: max loss is known at entry. 1-2% means a string of losers can't end you. Paper = 1 contract. |
| Contracts | `floor(account × 0.01 ÷ (max_loss × 100))` | Same sizing math as the swing strat, applied to spread max-loss. |
| Max concurrent positions | **2–3** | Correlated names (MSFT/AAPL/SPY all tech-beta). 3 spreads going wrong at once = one big correlated loss. |
| Daily stop | **2 losing trades → done for the day** | A regime that keeps failing means GEX flipped or it's a trend day. Stop feeding it. Prevents tilt. |
| Min credit/width | **≥ 0.20** (collect ≥20% of width) | If the credit is tiny (e.g. R/R 0.06), one loss erases ~16 wins. Skip walls that are too far OTM to pay. |
| ⚠️ **PDT rule** | Under **$25k**, max **3 day-trades / 5 days** | **A spread opened AND closed the same session = 1 day trade.** This is the single biggest practical constraint — see §5. |

**The PDT trap (read this):** these are 1-2 DTE spreads. If you open and close one the same day, it
counts as a day trade. Under $25k you get **3 per rolling 5 business days**. Two ways to live with it:
- **Plan to close next day** (the spread is 1-2 DTE, so holding overnight is fine) → not a day trade,
  but you carry **overnight gap risk** (a gap through your short strike past the wall).
- **Or budget your same-day closes** — treat day-trade slots as scarce, spend them only on your
  best/worst setups (take a great profit, or cut a clear thesis-break). In demo, track which trades
  *would* have been day trades so the constraint is real before live.

---

## 3. ENTRY — when to take a trade (and why each gate exists)

**ALL must be true. If any fails, no trade.**

1. **Regime = POSITIVE** (🟢 in the brief, not 🟡 NEUTRAL, not 🔴 NEGATIVE).
   *Why:* negative gamma = dealers amplify moves = your short gets run over. Neutral (spot within
   0.20% of the flip) can flip intraday — no stable pin to lean on.
2. **Spot is clearly on the right side of the gamma flip** for your side:
   - Bull **put** spread → spot **above** the flip (long-gamma support below).
   - Bear **call** spread → spot **below** the flip.
   *Why:* you're selling against the wall the dealers are defending; the flip is where that defense flips sign.
3. **Short strike sits at/just past a real wall** (put wall for puts, call wall for calls).
   *Why:* the wall is the dealer-hedging magnet — the level price struggles to cross.
4. **Bookmap confirms the wall is absorbing** — large resting bids (for a put-wall floor) /
   offers (for a call-wall ceiling) that are getting hit and *holding*, not pulling.
   *Why:* GEX is a positioning snapshot; Bookmap is the live tape. The wall only matters if real
   size is defending it **now**. No confirmation = no trade. This is the discretionary core.
5. **No earnings** for that name within ~3 days (brief flags ⚠️). *Why:* earnings = gap + IV crush
   chaos; the pin thesis dies.
6. **Time-of-day window:** enter roughly **10:00 AM – 2:30 PM ET**.
   *Why:* the first ~15-30 min is opening-auction chop and GEX is still resolving as flow hits; the
   last ~30-45 min has the highest gamma-into-close risk for a new same-day position.

---

## 4. HOLD — how long, and why

- **Target hold: minutes to a few hours**, up to next-day close. You are renting theta, not investing.
- **Never hold into the expiration hour.** *Why:* at expiry a short strike near the money has
  explosive gamma and **pin/assignment risk** — a tiny move flips it ITM and you're assigned shares.
  Close it before that, always.
- **Re-check GEX intraday.** If the regime flips POSITIVE→NEUTRAL/NEGATIVE while you're in, the pin
  premise is gone → manage toward the exit even if not stopped.

---

## 5. EXITS — SL and TP (with why)

### Take-profit
- **Close at +50% of the credit received.** (e.g. sold for $0.82 → buy back ~$0.41, bank ~$0.41.)
- *Why 50%:* the back half of a credit spread's profit takes the longest and carries the most
  gamma/pin risk (you're holding a near-worthless short into expiry to squeeze the last cents). Taking
  half early shortens time-in-trade, cuts that tail risk, frees capital/PDT slots, and historically
  improves *risk-adjusted* return vs holding to expiration. Win consistency > squeezing max credit.

### Stop-loss (two triggers — whichever hits first)
1. **Mechanical: loss = 2× credit received** → close. (Sold $0.82 → if it costs ~$1.64 to buy back, out.)
   *Why:* caps the loss well inside the spread's max loss. A 50%-win-rate book survives if winners
   bank +0.5×credit and losers are capped at −2×credit only when the rarer big move happens; letting
   losers run to full max-loss every time destroys the math.
2. **Thesis break (Bookmap): the wall gets swept** — absorbing size pulls/gets eaten and price
   punches through your short strike. **Exit immediately, don't wait for the 2× level.**
   *Why:* the entire reason you're in is "the wall holds." The moment the tape says it didn't, the
   trade is wrong — the 2× stop is just the backstop for when you're not watching.

### Time exit
- If neither TP nor SL hits and it's late in the session / near expiry → **close it** (see §4). Flat
  beats holding gamma overnight on a 1DTE.

---

## 6. The full daily loop

```
Pre-open / morning:
  python intraday_gex_brief.py --source schwab --dte 2
  -> note which names are 🟢 POSITIVE, their walls, and the suggested spreads.

For each 🟢 name, during 10:00-14:30 ET:
  1. Pull it up on Bookmap. Is the wall absorbing? (held = go, pulling/swept = skip)
  2. If yes -> python strike_helper.py SYMBOL --side put|call --level <wall>
  3. Size: 1-2% of account on max_loss. Place the defined-risk spread.
  4. Log it:  python journal.py add "symbol=...;regime=POSITIVE;side=...;short_K=...;
              long_K=...;width=...;credit=...;max_loss=...;contracts=...;bookmap_confirm=Y;
              entry_reason=..."
  5. Set TP +50% and SL 2x-credit. Watch the wall on Bookmap.

Manage:
  - Wall swept on Bookmap -> exit now.
  - +50% credit -> take it.
  - 2 losers today -> stop trading.
  - Never into the expiry hour.

End of trade: log exit -> python journal.py add "...exit_pnl=...;exit_reason=...;exit_date=..."
Weekly:        python journal.py stats   (win rate vs 62%, expectancy, rule-adherence audit)
```

---

## 7. What would tell us this DOESN'T work

After 20-30 logged paper trades, if any of these hold, we stop or rebuild:
- **Win rate < 62%** *and* **expectancy ≤ 0R** net → the pin edge isn't beating frictions.
- **POSITIVE-regime trades aren't clearly better than the off-regime ones** → GEX isn't adding signal.
- **Bookmap-confirmed trades aren't better than unconfirmed** → the discretionary step isn't helping.

The journal's adherence audit exists precisely to make these comparisons honest. Trade the rules,
log everything, let the data decide.
