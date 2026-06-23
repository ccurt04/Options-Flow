# Options Flow & NQ Gamma-Exposure Toolkit

A research toolkit for index/options trading built around **dealer gamma exposure
(GEX)** and an options-flow read on the Nasdaq-100. It pulls broker-grade option
greeks from the **Charles Schwab API**, computes labeled gamma levels, and pushes
an intraday brief to a **Telegram bot**.

## What's in here

- **`nq_levels.py`** — computes labeled NQ gamma-exposure levels (call/put walls,
  gamma flip, points of interest) from the QQQ option chain, scaled to live NQ price.
- **`schwab_auth.py` / `schwab_data.py`** — Schwab OAuth flow and option-chain/quote
  pulls (broker-grade greeks).
- **`gex.py` / `flow.py`** — gamma-exposure and options-flow computation.
- **`bs.py` / `option_model.py`** — Black-Scholes pricing and greeks (dividend-aware).
- **`credit_spread.py` / `strategy.py` / `strike_helper.py`** — a credit-spread
  strategy: candidate selection, strike helpers, and rules (see `STRATEGY_RULES.md`).
- **`options_backtest.py` / `options_iterate.py`** — backtesting and iteration.
- **`intraday_gex_brief.py` / `monitor.py` / `notify.py`** — the live loop that
  builds the GEX brief and sends it to Telegram.
- **`journal.py`** — paper-trade journaling.
- Design & strategy write-ups: `DESIGN.md`, `STRATEGY_RULES.md`,
  `BOOKMAP_CREDIT_SPREAD_PLAYBOOK.md`, `HANDOFF_OPTIONS_*.md`.

## APIs it connects

- **Charles Schwab API** — option chains, quotes, broker-grade greeks (OAuth).
- **Finnhub** — supplementary market data.
- **Telegram Bot API** — intraday brief delivery.
- *(optional: Alpha Vantage / FlashAlpha for cross-checks)*

## Setup

API keys are read from `Investment API Keys.txt` **one folder above** this project,
and Schwab OAuth tokens are cached in `schwab_tokens.json` — **both are git-ignored
and never committed.** Schwab requires a weekly re-auth; run `schwab_auth.py` to
refresh.

```bash
pip install requests numpy pandas scipy
python schwab_auth.py     # one-time / weekly: authorize Schwab
python nq_levels.py       # print labeled NQ gamma levels
python intraday_gex_brief.py
```

> Personal research project. Not investment advice.
